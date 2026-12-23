"""Real threads, real connections and real commits: what happens when tills race each other."""

import random
import threading
import uuid
from decimal import Decimal

import pytest
from django.db import connection, connections, transaction
from django.db.models import Sum

from catalog.forms import ProductForm
from catalog.models import Product
from inventory.models import StockMovement
from inventory.services import (
    CountIsStale,
    NotEnoughStock,
    StockError,
    adjust,
    find_mismatches,
    lock_products,
    record_count,
)
from purchasing.models import PurchaseLine, PurchaseOrder, Supplier
from purchasing.services import draft_from_suggestions, place, receive
from sales.models import Refund, Sale, SaleLine
from sales.services import SaleError, checkout, refund

pytestmark = pytest.mark.django_db(transaction=True)


def race(*jobs):
    """Run every job at the same moment, each on its own connection. Returns results or errors in order."""
    gate = threading.Barrier(len(jobs))
    results = [None] * len(jobs)

    def run(index, job):
        try:
            gate.wait(timeout=10)
            results[index] = job()
        except Exception as error:
            results[index] = error
        finally:
            connections.close_all()

    threads = [threading.Thread(target=run, args=pair) for pair in enumerate(jobs)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive(), "a job is stuck, which looks like a deadlock"
    return results


def of_type(results, kind):
    return [result for result in results if isinstance(result, kind)]


def test_the_last_item_is_sold_once(make_product, staff):
    product = make_product(stock=1)
    results = race(*[lambda: checkout(user=staff, items=[(product.pk, 1)])] * 8)
    assert len(of_type(results, Sale)) == 1
    assert len(of_type(results, NotEnoughStock)) == 7
    product.refresh_from_db()
    assert product.on_hand == 0
    assert Sale.objects.count() == 1
    assert find_mismatches() == []


def test_no_sale_is_lost_when_there_is_enough_stock(make_product, staff):
    product = make_product(stock=100)
    results = race(*[lambda: checkout(user=staff, items=[(product.pk, 3)])] * 12)
    assert len(of_type(results, Sale)) == 12, results
    product.refresh_from_db()
    assert product.on_hand == 100 - 36
    balances = list(product.movements.order_by("pk").values_list("balance", flat=True))
    assert balances == [100 - 3 * n for n in range(13)]


def test_baskets_in_opposite_order_do_not_deadlock(make_product, staff):
    first, second = make_product(stock=50), make_product(stock=50)
    one_way = [(first.pk, 1), (second.pk, 1)]
    results = race(
        *[lambda basket=basket: checkout(user=staff, items=basket) for basket in [one_way, one_way[::-1]] * 6]
    )
    assert len(of_type(results, Sale)) == 12, results
    assert set(Product.objects.values_list("on_hand", flat=True)) == {38}


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
def test_a_product_being_sold_can_go_on_an_order(make_product, owner):
    """Adding an order line checks the product row. If that had to wait for a sale's lock,
    the two could deadlock, which happened once in about 2,800 sales under load."""
    product = make_product(stock=5)
    order = PurchaseOrder.objects.create(supplier=Supplier.objects.create(name="Acme"), created_by=owner)

    def add_line():
        with connection.cursor() as cursor:
            cursor.execute("SET lock_timeout = '2s'")
        return PurchaseLine.objects.create(order=order, product=product, quantity=1, unit_cost=1)

    with transaction.atomic():
        lock_products([product.pk])
        [line] = race(add_line)
    assert isinstance(line, PurchaseLine), line


def test_a_double_click_makes_one_sale(make_product, staff):
    product = make_product(stock=10)
    key = uuid.uuid4()
    results = race(*[lambda: checkout(user=staff, items=[(product.pk, 2)], key=key)] * 6)
    assert len({sale.pk for sale in of_type(results, Sale)}) == 1
    assert len(of_type(results, Sale)) == 6, results
    product.refresh_from_db()
    assert product.on_hand == 8


def test_one_key_with_two_baskets_makes_one_sale(make_product, staff):
    products = [make_product(stock=5) for _ in range(2)]
    key = uuid.uuid4()
    results = race(
        *[lambda product=product: checkout(user=staff, items=[(product.pk, 1)], key=key) for product in products]
    )
    assert len(of_type(results, Sale)) == 1
    assert len(of_type(results, SaleError)) == 1
    assert Product.objects.aggregate(total=Sum("on_hand"))["total"] == 9


def test_a_delivery_booked_twice_counts_once(make_product, owner, staff):
    product = make_product()
    order = PurchaseOrder.objects.create(supplier=Supplier.objects.create(name="Acme"), created_by=owner)
    line = PurchaseLine.objects.create(order=order, product=product, quantity=20, unit_cost=Decimal("1.50"))
    place(order.pk)
    results = race(*[lambda: receive(order.pk, {line.pk: 5}, staff, seen=0)] * 5)
    assert len(of_type(results, PurchaseOrder)) == 1
    product.refresh_from_db()
    assert product.on_hand == 5


def test_reorder_clicked_twice_drafts_one_order(make_product, owner):
    supplier = Supplier.objects.create(name="Acme")
    make_product(stock=1, supplier=supplier, reorder_level=5, target_stock=10)
    results = race(*[lambda: draft_from_suggestions(supplier, owner)] * 4)
    assert len(of_type(results, PurchaseOrder)) == 1, results
    assert PurchaseLine.objects.get().quantity == 9


def test_two_refunds_cannot_give_back_more_than_was_sold(make_product, owner):
    product = make_product(stock=5)
    sale = checkout(user=owner, items=[(product.pk, 3)])
    line = sale.lines.get()
    results = race(*[lambda: refund(sale_id=sale.pk, quantities={line.pk: 2}, user=owner)] * 4)
    assert len(of_type(results, Refund)) == 1
    product.refresh_from_db()
    assert product.on_hand == 4


def test_editing_a_product_does_not_undo_a_sale(make_product, owner, staff):
    """The edit form was opened before the sale, and is saved after it."""
    product = make_product(name="Tea", stock=10)
    opened = Product.objects.get(pk=product.pk)
    checkout(user=staff, items=[(product.pk, 4)])
    data = {"name": "Green tea", "sku": product.sku, "price": "3.00", "reorder_level": 0, "target_stock": 0}
    form = ProductForm({**data, "is_active": "on"}, instance=opened)
    assert form.is_valid(), form.errors
    form.save()
    product.refresh_from_db()
    assert (product.name, product.on_hand) == ("Green tea", 6)
    assert find_mismatches() == []


def test_a_busy_day_adds_up(make_product, owner, staff):
    """Sales, refunds, breakages, counts and deliveries on the same few products, all at once."""
    products = [make_product(stock=30, cost="2.00") for _ in range(4)]
    supplier = Supplier.objects.create(name="Acme")
    expected = (SaleError, StockError)

    def worker(seed):
        rng = random.Random(seed)

        def work():
            done = 0
            for _ in range(15):
                product = rng.choice(products)
                action = rng.random()
                try:
                    if action < 0.6:
                        basket = rng.sample(products, rng.randint(1, 3))
                        checkout(user=staff, items=[(item.pk, rng.randint(1, 4)) for item in basket])
                    elif action < 0.7:
                        line = SaleLine.objects.order_by("?").first()
                        if line:
                            refund(sale_id=line.sale_id, quantities={line.pk: 1}, user=owner)
                    elif action < 0.8:
                        adjust(product, kind="damaged", quantity=1, user=owner)
                    elif action < 0.9:
                        seen = Product.objects.get(pk=product.pk).on_hand
                        record_count(product, counted=seen + rng.randint(0, 2), seen=seen, user=owner)
                    else:
                        order = PurchaseOrder.objects.create(supplier=supplier, created_by=owner)
                        line = PurchaseLine.objects.create(
                            order=order, product=product, quantity=6, unit_cost=Decimal("2.40")
                        )
                        place(order.pk)
                        receive(order.pk, {line.pk: 6}, staff)
                    done += 1
                except expected:
                    pass  # sold out, or the count went stale: both are correct answers
            return done

        return work

    results = race(*[worker(seed) for seed in range(8)])
    assert all(isinstance(result, int) for result in results), results
    assert sum(results) > 40
    assert find_mismatches() == []
    assert not Product.objects.filter(on_hand__lt=0).exists()
    sold = SaleLine.objects.aggregate(total=Sum("quantity"))["total"]
    in_ledger = StockMovement.objects.filter(kind="sale").aggregate(total=Sum("quantity"))["total"]
    assert in_ledger == -sold


def test_a_count_does_not_wipe_out_a_sale(make_product, owner, staff):
    product = make_product(stock=10)
    checkout(user=staff, items=[(product.pk, 1)])
    with pytest.raises(CountIsStale, match="changed from 10 to 9"):
        record_count(product, counted=10, seen=10, user=owner)
    product.refresh_from_db()
    assert product.on_hand == 9
