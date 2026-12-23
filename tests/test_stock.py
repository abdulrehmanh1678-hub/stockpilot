from decimal import Decimal

import pytest
from django.core.management import CommandError, call_command
from django.db import IntegrityError, transaction

from catalog.models import Product
from inventory.models import StockMovement
from inventory.services import Change, NotEnoughStock, StockError, adjust, find_mismatches, post_movements, record_count

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("stock_adds_up")]
KIND = StockMovement.Kind


def test_every_change_leaves_a_ledger_line(make_product, owner):
    product = make_product(stock=10)
    adjust(product, kind="damaged", quantity=3, user=owner, note="Dropped")
    adjust(product, kind="found", quantity=1, user=owner)
    record_count(product, counted=12, seen=8, user=owner)
    rows = list(product.movements.order_by("pk").values_list("kind", "quantity", "balance"))
    assert rows == [("opening", 10, 10), ("damaged", -3, 7), ("found", 1, 8), ("count", 4, 12)]


def test_a_batch_is_all_or_nothing(make_product, owner):
    plenty, scarce = make_product(stock=10), make_product(name="Honey", stock=1)
    with pytest.raises(NotEnoughStock, match="Honey: 2 wanted, 1 in stock"):
        post_movements([Change(plenty.pk, -5), Change(scarce.pk, -2)], kind=KIND.SALE, user=owner)
    plenty.refresh_from_db()
    assert plenty.on_hand == 10


def test_one_product_on_two_lines_is_added_up_first(make_product, owner):
    product = make_product(stock=5)
    with pytest.raises(NotEnoughStock):
        post_movements([Change(product.pk, -3), Change(product.pk, -3)], kind=KIND.SALE, user=owner)


def test_unknown_product_is_refused(make_product, owner):
    with pytest.raises(StockError, match="no longer exists"):
        post_movements([Change(999_999, 1)], kind=KIND.FOUND, user=owner)


@pytest.mark.parametrize("kind", ["sale", "delivery", "nonsense"])
def test_adjust_only_takes_adjustment_reasons(make_product, owner, kind):
    with pytest.raises(StockError, match="Choose a reason"):
        adjust(make_product(stock=5), kind=kind, quantity=1, user=owner)


def test_adjust_needs_a_real_quantity(make_product, owner):
    with pytest.raises(StockError):
        adjust(make_product(stock=5), kind="lost", quantity=-1, user=owner)


def test_a_count_that_matches_changes_nothing(make_product, owner):
    product = make_product(stock=5)
    assert record_count(product, counted=5, seen=5, user=owner) is None
    assert product.movements.count() == 1


def test_average_cost_is_weighted(make_product, owner):
    product = make_product(stock=10, cost="1.00")
    post_movements([Change(product.pk, 30, Decimal("2.00"))], kind=KIND.DELIVERY, user=owner)
    product.refresh_from_db()
    assert product.average_cost == Decimal("1.7500")
    adjust(product, kind="lost", quantity=20, user=owner)
    product.refresh_from_db()
    assert product.average_cost == Decimal("1.7500")  # losing stock doesn't change what each one cost


def test_the_ledger_cannot_be_edited(make_product):
    movement = make_product(stock=3).movements.get()
    movement.quantity = 30
    with pytest.raises(TypeError):
        movement.save()
    with pytest.raises(TypeError):
        movement.delete()


def test_stock_cannot_be_written_through_the_model(make_product):
    product = make_product(stock=3)
    product.on_hand = 99
    product.save()
    product.refresh_from_db()
    assert product.on_hand == 3
    with pytest.raises(ValueError, match="go through"):
        product.save(update_fields=["on_hand"])
    with pytest.raises(ValueError, match="start at zero"):
        Product.objects.create(sku="X", name="X", price=1, on_hand=5)


def test_the_database_itself_refuses_negative_stock(make_product):
    product = make_product(stock=3)
    with pytest.raises(IntegrityError), transaction.atomic():
        Product.objects.filter(pk=product.pk).update(on_hand=-1)


def test_check_stock_command_finds_tampering(make_product, capsys):
    product = make_product(stock=3)
    call_command("check_stock")
    Product.objects.filter(pk=product.pk).update(on_hand=7)
    with pytest.raises(CommandError, match="1 product"):
        call_command("check_stock")
    assert "stock says 7, ledger adds up to 3" in capsys.readouterr().err
    Product.objects.filter(pk=product.pk).update(on_hand=3)
    StockMovement.objects.filter(product=product).update(balance=9)
    assert "running balance" in find_mismatches()[0][2]
    StockMovement.objects.filter(product=product).update(balance=3)


def test_low_stock(make_product):
    make_product(name="fine", stock=6, reorder_level=5)
    make_product(name="at the level", stock=5, reorder_level=5)
    make_product(name="none left", reorder_level=5)
    make_product(name="no alert", reorder_level=0)
    make_product(name="retired", reorder_level=5, is_active=False)
    assert {product.name for product in Product.objects.low()} == {"at the level", "none left"}
    assert all(product.is_low for product in Product.objects.low())


def test_count_and_adjust_pages(as_owner, make_product):
    product = make_product(name="Jam", stock=10)
    url = f"/products/{product.pk}/stock"
    page = as_owner.post(url, {"form": "count", "counted": 8, "seen": 10}, follow=True)
    assert b"Jam: 8 in stock" in page.content
    page = as_owner.post(url, {"form": "count", "counted": 8, "seen": 10}, follow=True)
    assert b"while you were counting" in page.content
    as_owner.post(url, {"form": "adjust", "kind": "own_use", "quantity": 2, "note": "Tasting"})
    page = as_owner.post(url, {"form": "adjust", "kind": "lost", "quantity": 50}, follow=True)
    assert b"Not enough stock" in page.content
    page = as_owner.post(url, {"form": "adjust", "kind": "sale", "quantity": 1})
    assert b"Select a valid choice" in page.content
    product.refresh_from_db()
    assert product.on_hand == 6
