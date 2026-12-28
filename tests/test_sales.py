import json
import random
import uuid
from decimal import Decimal

import pytest

from accounts.models import ShopSettings
from catalog.models import Product
from catalog.money import share_out
from inventory.services import NotEnoughStock
from sales.models import Refund, Sale
from sales.services import PriceChanged, SaleError, checkout, refund, work_out

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("stock_adds_up")]
D = Decimal


def set_shop(**fields):
    ShopSettings(**fields).save()


# --- money -----------------------------------------------------------------


def test_shares_always_add_up():
    rng = random.Random(1)
    for _ in range(500):
        weights = [D(rng.randrange(0, 5000)) / 100 for _ in range(rng.randint(1, 9))]
        total = D(rng.randrange(0, 20000)) / 100
        parts = share_out(total, weights)
        assert sum(parts) == (total if sum(weights) else 0)
        assert all(part >= 0 for part in parts)


@pytest.mark.parametrize("included", [True, False])
def test_line_figures_add_up_to_the_sale(included):
    rng = random.Random(2)
    for _ in range(300):
        amounts = [D(rng.randrange(1, 9000)) / 100 for _ in range(rng.randint(1, 8))]
        sums = work_out(
            amounts,
            discount_percent=D(rng.choice(["0", "5", "12.5", "33.33", "100"])),
            tax_rates=[D(rng.choice(["0", "8", "17.5", "20"])) for _ in amounts],
            tax_included=included,
        )
        assert sum(sums.line_totals) == sums.total
        assert sum(sums.line_taxes) == sums.tax
        assert sum(sums.line_discounts) == sums.discount


def test_tax_on_top_and_tax_inside():
    on_top = work_out([D("10.00")], discount_percent=D(10), tax_rates=[D(20)], tax_included=False)
    assert (on_top.discount, on_top.tax, on_top.total) == (D("1.00"), D("1.80"), D("10.80"))
    inside = work_out([D("12.00")], discount_percent=D(0), tax_rates=[D(20)], tax_included=True)
    assert (inside.tax, inside.total) == (D("2.00"), D("12.00"))


def test_tax_is_rounded_once_for_each_rate():
    # Three lines at 5% of 0.10 are 0.015 of tax together. Rounded one by one they would be 0.03.
    amounts = [D("0.10"), D("0.10"), D("0.10"), D("1.00"), D("4.00")]
    sums = work_out(amounts, discount_percent=D(0), tax_rates=[D(5), D(5), D(5), D(20), D(0)], tax_included=False)
    assert (sum(sums.line_taxes[:3]), sums.line_taxes[3:]) == (D("0.02"), [D("0.20"), D("0.00")])
    assert (sums.tax, sums.total) == (D("0.22"), D("5.52"))


# --- selling ---------------------------------------------------------------


def test_a_sale_copies_what_it_needs(make_product, staff):
    tea = make_product(name="Tea", stock=10, cost="1.25", price="3.00")
    sale = checkout(user=staff, items=[(tea.pk, 2)], cash_received=D(10))
    Product.objects.filter(pk=tea.pk).update(name="Coffee", price=D(9))
    line = sale.lines.get()
    assert (line.name, line.unit_price, line.unit_cost, line.total) == ("Tea", D("3.00"), D("1.25"), D("6.00"))
    assert sale.change_due == D("4.00")
    movement = sale.movements.get()
    assert (movement.quantity, movement.balance, movement.user) == (-2, 8, staff)


def test_a_failed_sale_leaves_nothing_behind(make_product, staff):
    tea, jam = make_product(stock=10), make_product(name="Jam", stock=1)
    with pytest.raises(NotEnoughStock, match="Jam: 2 wanted, 1 in stock"):
        checkout(user=staff, items=[(tea.pk, 1), (jam.pk, 2)])
    assert not Sale.objects.exists()
    tea.refresh_from_db()
    assert tea.on_hand == 10


def test_the_same_product_twice_is_one_line(make_product, staff):
    tea = make_product(stock=3)
    assert checkout(user=staff, items=[(tea.pk, 1), (tea.pk, 2)]).lines.get().quantity == 3
    with pytest.raises(NotEnoughStock):
        checkout(user=staff, items=[(tea.pk, 1), (tea.pk, 1)])


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"items": []}, "empty"),
        ({"quantity": 0}, "1 or more"),
        ({"quantity": -5}, "1 or more"),
        ({"quantity": 10_000}, "too big"),
        ({"payment": "iou"}, "how the customer is paying"),
        ({"discount_percent": D("-1")}, "between 0 and 100"),
        ({"discount_percent": D("100.5")}, "between 0 and 100"),
        ({"cash_received": D("1.99")}, "less than the total"),
    ],
)
def test_bad_baskets_are_refused(make_product, owner, change, message):
    tea = make_product(stock=5, price="2.00")
    basket = {"items": [(tea.pk, change.pop("quantity", 1))], **change}
    with pytest.raises(SaleError, match=message):
        checkout(user=owner, **basket)
    assert not Sale.objects.exists()


def test_a_product_that_is_not_for_sale(make_product, staff):
    old = make_product(name="Old mug", stock=5, is_active=False)
    with pytest.raises(SaleError, match="Old mug is no longer for sale"):
        checkout(user=staff, items=[(old.pk, 1)])


def test_a_price_change_is_not_charged_quietly(make_product, staff):
    tea = make_product(stock=5, price="2.00")
    with pytest.raises(PriceChanged, match=r"now 2\.00, not 1\.80"):
        checkout(user=staff, items=[(tea.pk, 1)], expected_total=D("1.80"))


def test_staff_discounts_have_a_limit(make_product, staff, owner):
    set_shop(staff_discount_limit=D(10))
    tea = make_product(stock=5, price="10.00")
    assert checkout(user=staff, items=[(tea.pk, 1)], discount_percent=D(10)).total == D("9.00")
    with pytest.raises(SaleError, match="up to 10% off"):
        checkout(user=staff, items=[(tea.pk, 1)], discount_percent=D("10.01"))
    assert checkout(user=owner, items=[(tea.pk, 1)], discount_percent=D(50)).total == D("5.00")


def test_a_used_key_does_not_hide_a_changed_basket(make_product, staff, owner):
    tea, key = make_product(stock=5), uuid.uuid4()
    first = checkout(user=staff, items=[(tea.pk, 1)], key=key)
    assert checkout(user=staff, items=[(tea.pk, 1)], key=key) == first
    with pytest.raises(SaleError, match=f"already sold as {first.number}"):
        checkout(user=staff, items=[(tea.pk, 2)], key=key)
    with pytest.raises(SaleError, match="someone else"):
        checkout(user=owner, items=[(tea.pk, 1)], key=key)


# --- refunds ---------------------------------------------------------------


def test_products_with_a_tax_rate_of_their_own(make_product, owner, as_owner):
    set_shop(tax_rate=D(20))
    mug = make_product(name="Mug", stock=5, price="10.00")
    book = make_product(name="Book", stock=5, price="10.00", tax_rate=D(0))
    heater = make_product(name="Heater", stock=5, price="10.00", tax_rate=D(5))
    sale = checkout(user=owner, items=[(mug.pk, 1), (book.pk, 1), (heater.pk, 2)], discount_percent=D(10))
    assert {line.name: line.tax for line in sale.lines.all()} == {"Mug": D("1.80"), "Book": 0, "Heater": D("0.90")}
    assert (sale.tax, sale.total) == (D("2.70"), D("38.70"))
    assert sale.taxes == [(D(20), D("1.80")), (D(5), D("0.90"))]

    receipt = as_owner.get(f"/sales/{sale.pk}").content.decode()
    assert "Tax 20%</dt><dd>$1.80" in receipt
    assert "Tax 5%</dt><dd>$0.90" in receipt
    assert "Tax 0%" not in receipt

    # The shop's rate and the product's change later. The receipt and the refund stay as they were.
    set_shop(tax_rate=D(25))
    heater.tax_rate = None
    heater.save()
    made = refund(sale_id=sale.pk, quantities={sale.lines.get(product=heater).pk: 1}, user=owner)
    assert (made.total, made.lines.get().tax) == (D("9.45"), D("0.45"))
    assert as_owner.get(f"/sales/{sale.pk}").content.decode().count("Tax 5%") == 1


def test_the_sell_screen_is_told_the_rate_and_a_change_is_noticed(make_product, owner, as_owner):
    set_shop(tax_rate=D(20))
    tea = make_product(name="Tea", stock=5, price="10.00")
    book = make_product(name="Book", stock=5, price="10.00", tax_rate=D(0))
    found = as_owner.get("/sell/search").json()["products"]
    assert {item["name"]: D(item["tax"]) for item in found} == {"Tea": 20, "Book": 0}
    checkout(user=owner, items=[(book.pk, 1), (tea.pk, 1)], expected_total=D("22.00"))
    book.tax_rate = None
    book.save()
    with pytest.raises(PriceChanged, match=r"tax rate changed .* now 24\.00, not 22\.00"):
        checkout(user=owner, items=[(book.pk, 1), (tea.pk, 1)], expected_total=D("22.00"))


def test_a_basket_too_big_for_the_database_is_refused(make_product, owner):
    tower = make_product(stock=9999, price="99999999.99")
    with pytest.raises(SaleError, match="too big"):
        checkout(user=owner, items=[(tower.pk, 9999)], discount_percent=D(100))


def test_refunding_one_at_a_time_gives_back_the_exact_total(make_product, owner):
    set_shop(tax_rate=D("7.5"))
    pens = make_product(stock=10, price="3.33")
    sale = checkout(user=owner, items=[(pens.pk, 7)], discount_percent=D(10))
    line = sale.lines.get()
    for _ in range(7):
        refund(sale_id=sale.pk, quantities={line.pk: 1}, user=owner)
    assert sale.refunded == sale.total
    assert sum(row.tax for item in Refund.objects.all() for row in item.lines.all()) == sale.tax
    pens.refresh_from_db()
    assert pens.on_hand == 10
    with pytest.raises(SaleError, match="0 left to refund"):
        refund(sale_id=sale.pk, quantities={line.pk: 1}, user=owner)


def test_a_damaged_return_stays_out_of_stock(make_product, owner):
    mug = make_product(stock=5)
    sale = checkout(user=owner, items=[(mug.pk, 2)])
    refund(sale_id=sale.pk, quantities={sale.lines.get().pk: 2}, user=owner, restock=False)
    mug.refresh_from_db()
    assert mug.on_hand == 3


def test_a_return_comes_back_at_the_cost_it_left_with(make_product, owner):
    mug = make_product(stock=1, cost="4.00")
    sale = checkout(user=owner, items=[(mug.pk, 1)])
    refund(sale_id=sale.pk, quantities={sale.lines.get().pk: 1}, user=owner)
    mug.refresh_from_db()
    assert (mug.on_hand, mug.average_cost) == (1, D("4.00"))


def test_refunds_are_for_owners_and_for_this_sale(make_product, owner, staff):
    mug = make_product(stock=5)
    sale, other = (checkout(user=owner, items=[(mug.pk, 1)]) for _ in range(2))
    with pytest.raises(SaleError, match="Only an owner"):
        refund(sale_id=sale.pk, quantities={sale.lines.get().pk: 1}, user=staff)
    with pytest.raises(SaleError, match="aren't part of this sale"):
        refund(sale_id=sale.pk, quantities={other.lines.get().pk: 1}, user=owner)
    with pytest.raises(SaleError, match="how many"):
        refund(sale_id=sale.pk, quantities={sale.lines.get().pk: 0}, user=owner)


def test_refund_form(as_owner, owner, make_product):
    mug = make_product(name="Mug", stock=5, price="4.00")
    sale = checkout(user=owner, items=[(mug.pk, 3)])
    line, url = sale.lines.get(), f"/sales/{sale.pk}/refund"
    form = {f"r{line.pk}": "1", "key": str(uuid.uuid4()), "restock": "yes", "reason": "Chipped"}
    page = as_owner.post(url, form, follow=True)
    assert b"Refunded 4.00" in page.content
    as_owner.post(url, form)  # the same form again, as a double-click would send it
    assert Refund.objects.count() == 1
    for bad in ({f"r{line.pk}": "lots"}, {"key": "nope"}, {f"r{line.pk}": "9"}):
        as_owner.post(url, {**form, "key": str(uuid.uuid4()), **bad})
    assert Refund.objects.count() == 1


# --- the sell screen's own requests ----------------------------------------


def post(client, **changes):
    body = {"key": str(uuid.uuid4()), "payment": "cash", "discount": "0", "cash": "", **changes}
    return client.post("/sell/checkout", json.dumps(body), content_type="application/json")


def test_checkout_over_http(as_staff, make_product):
    tea = make_product(stock=5, price="2.50")
    answer = post(as_staff, items=[{"id": tea.pk, "quantity": 2}], total="5.00", cash="10")
    assert answer.status_code == 200
    data = answer.json()
    assert (data["total"], data["change"]) == ("5.00", "5.00")
    assert b"Tea" not in as_staff.get(data["receipt"]).content
    assert data["number"].encode() in as_staff.get(data["receipt"]).content


def test_a_price_sent_by_the_browser_is_ignored(as_staff, make_product):
    tea = make_product(stock=5, price="2.50")
    answer = post(as_staff, items=[{"id": tea.pk, "quantity": 1, "price": "0.01"}], total="0.01")
    assert answer.status_code == 409
    assert not Sale.objects.exists()


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        "[]",
        "{}",
        '{"key": "x", "items": [], "payment": "cash"}',
        '{"key": "KEY", "items": [{"id": "1", "quantity": 1}], "payment": "cash", "total": "1"}',
        '{"key": "KEY", "items": [{"id": 1, "quantity": 1.5}], "payment": "cash", "total": "1"}',
        '{"key": "KEY", "items": [{"id": true, "quantity": 1}], "payment": "cash", "total": "1"}',
        '{"key": "KEY", "items": [{"id": 99999999999999999999, "quantity": 1}], "payment": "cash", "total": "1"}',
        '{"key": "KEY", "items": [{"id": 1, "quantity": 1}], "payment": "cash", "total": "NaN"}',
        '{"key": "KEY", "items": [{"id": 1, "quantity": 1}], "payment": "cash", "total": "1", "discount": "1e99"}',
        '{"key": "KEY", "items": [{"id": 1, "quantity": 1}], "payment": "cash"}',
    ],
)
def test_nonsense_gets_a_message_and_not_a_crash(as_staff, body):
    body = body.replace("KEY", str(uuid.uuid4()))
    answer = as_staff.post("/sell/checkout", body, content_type="application/json")
    assert answer.status_code == 409
    assert answer.json()["error"]


def test_search_finds_barcodes_and_words(as_staff, make_product):
    tea = make_product(name="Green tea", stock=5, barcode="123456789")
    make_product(name="Green soap", stock=0)
    make_product(name="Green paint", stock=5, is_active=False)
    found = as_staff.get("/sell/search", {"q": "123456789"}).json()
    assert found["exact"]["id"] == tea.pk
    found = as_staff.get("/sell/search", {"q": "gree"}).json()
    assert [item["name"] for item in found["products"]] == ["Green tea", "Green soap"]
    assert found["exact"] is None
    assert as_staff.get("/sell/search", {"q": "te\x00a"}).status_code == 200
