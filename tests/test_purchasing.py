from decimal import Decimal

import pytest

from purchasing.models import PurchaseLine, PurchaseOrder, Supplier
from purchasing.services import (
    OrderError,
    cancel,
    close,
    draft_from_suggestions,
    on_order_by_product,
    place,
    receive,
    suggestions,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("stock_adds_up")]
Status = PurchaseOrder.Status


@pytest.fixture
def supplier(db):
    return Supplier.objects.create(name="Acme")


@pytest.fixture
def order(supplier, owner, make_product):
    order = PurchaseOrder.objects.create(supplier=supplier, created_by=owner)
    for cost in ("1.50", "2.50"):
        PurchaseLine.objects.create(order=order, product=make_product(), quantity=10, unit_cost=Decimal(cost))
    return order


def test_a_delivery_in_two_parts(order, staff):
    first, second = order.lines.all()
    place(order.pk)
    assert receive(order.pk, {first.pk: 10, second.pk: 4}, staff).status == Status.PARTIAL
    second.refresh_from_db()
    assert second.outstanding == 6
    done = receive(order.pk, {first.pk: 0, second.pk: 6}, staff)
    assert done.status == Status.RECEIVED
    assert done.received_at
    second.product.refresh_from_db()
    assert (second.product.on_hand, second.product.average_cost) == (10, Decimal("2.50"))
    assert [row.quantity for row in second.product.movements.order_by("pk")] == [4, 6]


def test_what_cannot_be_received(order, staff):
    line = order.lines.first()
    with pytest.raises(OrderError, match="isn't waiting"):
        receive(order.pk, {line.pk: 1}, staff)
    place(order.pk)
    with pytest.raises(OrderError, match="only 10 still to come"):
        receive(order.pk, {line.pk: 11}, staff)
    with pytest.raises(OrderError, match="how many"):
        receive(order.pk, {line.pk: 0}, staff)
    with pytest.raises(OrderError, match="Check the quantities"):
        receive(order.pk, {line.pk: -1}, staff)
    with pytest.raises(OrderError, match="Check the quantities"):
        receive(order.pk, {999_999: 1}, staff)
    with pytest.raises(OrderError, match="already booked"):
        receive(order.pk, {line.pk: 1}, staff, seen=3)


def test_closing_an_order_when_the_rest_is_not_coming(supplier, owner, make_product, as_owner):
    product = make_product(stock=2, supplier=supplier, reorder_level=5, target_stock=20)
    order = draft_from_suggestions(supplier, owner)
    with pytest.raises(OrderError, match="arrived in part"):
        close(order.pk)
    place(order.pk)
    receive(order.pk, {order.lines.get().pk: 1}, owner)
    # Waiting for 17 that will never come, the reorder list says to buy nothing.
    assert on_order_by_product() == {product.pk: 17}
    assert [item.quantity for item in suggestions()] == [0]

    page = as_owner.post(f"/orders/{order.pk}/close", follow=True)
    assert "Closed with 17 items that never came." in page.content.decode()
    order.refresh_from_db()
    assert (order.status, order.is_open, bool(order.received_at)) == (Status.RECEIVED, False, True)
    assert on_order_by_product() == {}
    assert [item.quantity for item in suggestions()] == [17]
    with pytest.raises(OrderError, match="isn't waiting"):
        receive(order.pk, {order.lines.get().pk: 1}, owner)


def test_order_steps(order, supplier, owner, staff):
    place(order.pk)
    with pytest.raises(OrderError, match="already placed"):
        place(order.pk)
    receive(order.pk, {order.lines.first().pk: 1}, staff)
    with pytest.raises(OrderError, match="nothing received"):
        cancel(order.pk)
    empty = PurchaseOrder.objects.create(supplier=supplier, created_by=owner)
    with pytest.raises(OrderError, match="at least one product"):
        place(empty.pk)
    assert cancel(empty.pk).status == Status.CANCELLED


def test_suggestions_count_what_is_already_coming(make_product, supplier, owner):
    tea = make_product(name="Tea", stock=2, supplier=supplier, reorder_level=5, target_stock=20)
    make_product(name="Plenty", stock=50, supplier=supplier, reorder_level=5, target_stock=20)
    make_product(name="No target", stock=5, reorder_level=5)
    assert {item.product.name: item.quantity for item in suggestions()} == {"Tea": 18, "No target": 1}
    order = draft_from_suggestions(supplier, owner)
    line = order.lines.get()
    assert (line.product, line.quantity, line.unit_cost) == (tea, 18, Decimal("1.00"))
    with pytest.raises(OrderError, match="Nothing from Acme"):
        draft_from_suggestions(supplier, owner)
    cancel(order.pk)
    assert draft_from_suggestions(supplier, owner).lines.get().quantity == 18


def test_the_whole_order_through_the_pages(as_owner, supplier, make_product):
    tea, jam = make_product(name="Tea", stock=4, cost="1.10"), make_product(name="Jam")
    as_owner.post("/orders/new", {"supplier": supplier.pk, "note": ""})
    order = PurchaseOrder.objects.get()
    lines = f"/orders/{order.pk}/lines"
    as_owner.post(lines, {"product": tea.pk, "quantity": 5, "cost": ""})
    as_owner.post(lines, {"product": jam.pk, "quantity": 5, "cost": "2"})
    first, second = order.lines.all()
    assert first.unit_cost == Decimal("1.10")  # no cost typed, so the last known one is used

    page = as_owner.post(lines, {"product": tea.pk, "quantity": 5}, follow=True)
    assert b"on this order yet" in page.content
    values = {f"q{first.pk}": 8, f"c{first.pk}": "1.20", f"q{second.pk}": 0, f"c{second.pk}": "2"}
    as_owner.post(lines, values)
    assert [(line.product, line.quantity) for line in order.lines.all()] == [(tea, 8)]
    page = as_owner.post(lines, {f"q{first.pk}": "x"}, follow=True)
    assert b"check the quantity" in page.content

    as_owner.post(f"/orders/{order.pk}/place")
    page = as_owner.post(lines, values, follow=True)
    assert b"Only a draft can be changed" in page.content
    page = as_owner.post(f"/orders/{order.pk}/receive", {f"r{first.pk}": "8", "seen": "0"}, follow=True)
    assert b"Stock is up to date" in page.content
    tea.refresh_from_db()
    assert tea.on_hand == 12
    page = as_owner.post(f"/orders/{order.pk}/cancel", follow=True)
    assert b"nothing received" in page.content


def test_staff_can_book_in_a_delivery(as_staff, order):
    place(order.pk)
    first, second = order.lines.all()
    url = f"/orders/{order.pk}/receive"
    assert b"whole number" in as_staff.post(url, {f"r{first.pk}": "1.5", "seen": "0"}, follow=True).content
    as_staff.post(url, {f"r{first.pk}": "10", f"r{second.pk}": "10", "seen": "0"})
    order.refresh_from_db()
    assert order.status == Status.RECEIVED
