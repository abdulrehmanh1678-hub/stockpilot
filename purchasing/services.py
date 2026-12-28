"""Ordering from suppliers and receiving deliveries."""

from collections import defaultdict
from dataclasses import dataclass

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from catalog.models import Product
from inventory.models import StockMovement
from inventory.services import Change, StockError, post_movements

from .models import PurchaseLine, PurchaseOrder, Supplier


class OrderError(StockError):
    pass


@dataclass
class Suggestion:
    product: Product
    on_order: int
    quantity: int


def _lock(order_id):
    return PurchaseOrder.objects.select_for_update(no_key=True).get(pk=order_id)


def on_order_by_product():
    """How many of each product are on orders that haven't arrived, drafts included."""
    waiting = (
        PurchaseLine.objects.filter(order__status__in=[PurchaseOrder.Status.DRAFT, *PurchaseOrder.OPEN])
        .order_by()
        .values("product")
        .annotate(coming=Sum(F("quantity") - F("received")))
        .values_list("product", "coming")
    )
    return dict(waiting)


def suggestions():
    """Low products, how many are already coming, and how many more to order."""
    coming = on_order_by_product()
    result = []
    for product in Product.objects.low().select_related("supplier", "category"):
        aim = max(product.target_stock, product.reorder_level + 1)
        on_order = coming.get(product.pk, 0)
        result.append(Suggestion(product, on_order, max(0, aim - product.on_hand - on_order)))
    return result


def last_cost(product):
    line = product.purchase_lines.exclude(order__status=PurchaseOrder.Status.CANCELLED).order_by("-id").first()
    return line.unit_cost if line else product.average_cost


@transaction.atomic
def draft_from_suggestions(supplier, user):
    """Turn the reorder suggestions for one supplier into a draft order."""
    # Taking the supplier's lock stops a double-click from making two drafts.
    supplier = Supplier.objects.select_for_update(no_key=True).get(pk=supplier.pk)
    needed = [item for item in suggestions() if item.product.supplier_id == supplier.pk and item.quantity]
    if not needed:
        raise OrderError(f"Nothing from {supplier.name} needs ordering right now.")
    order = PurchaseOrder.objects.create(supplier=supplier, created_by=user, note="From reorder suggestions")
    PurchaseLine.objects.bulk_create(
        PurchaseLine(
            order=order, product=item.product, quantity=item.quantity, unit_cost=round(last_cost(item.product), 2)
        )
        for item in needed
    )
    return order


@transaction.atomic
def place(order_id, at=None):
    order = _lock(order_id)
    if order.status != PurchaseOrder.Status.DRAFT:
        raise OrderError(f"{order.number} was already placed.")
    if not order.lines.exists():
        raise OrderError("Add at least one product first.")
    order.status = PurchaseOrder.Status.ORDERED
    order.ordered_at = at or timezone.now()
    order.save(update_fields=["status", "ordered_at"])
    return order


@transaction.atomic
def cancel(order_id):
    order = _lock(order_id)
    if order.status not in (PurchaseOrder.Status.DRAFT, PurchaseOrder.Status.ORDERED):
        raise OrderError("Only an order with nothing received can be cancelled.")
    order.status = PurchaseOrder.Status.CANCELLED
    order.save(update_fields=["status"])
    return order


@transaction.atomic
def close(order_id, at=None):
    """Stop waiting for the rest of a delivery, so it no longer counts as on its way."""
    order = _lock(order_id)
    if order.status != PurchaseOrder.Status.PARTIAL:
        raise OrderError("Only an order that arrived in part can be closed.")
    order.status = PurchaseOrder.Status.RECEIVED
    order.received_at = at or timezone.now()
    order.save(update_fields=["status", "received_at"])
    return order


@transaction.atomic
def receive(order_id, quantities, user, *, seen=None, at=None):
    """Book a delivery into stock. ``quantities`` maps order line ids to how many arrived.

    ``seen`` is how many had already been received when the form was opened. A second click
    on the button brings the old figure, so it is refused instead of doubling the stock.
    """
    order = _lock(order_id)
    if not order.is_open:
        raise OrderError(f"{order.number} isn't waiting for a delivery.")
    lines = {line.pk: line for line in order.lines.all()}
    if seen is not None and seen != sum(line.received for line in lines.values()):
        raise OrderError("Someone already booked in part of this delivery. Check the figures and try again.")
    arrived = defaultdict(int)
    for pk, quantity in quantities.items():
        if quantity < 0 or pk not in lines:
            raise OrderError("Check the quantities and try again.")
        if quantity > lines[pk].outstanding:
            raise OrderError(f"{lines[pk].product.name}: only {lines[pk].outstanding} still to come.")
        if quantity:
            arrived[pk] = quantity
    if not arrived:
        raise OrderError("Enter how many items arrived.")

    moment = at or timezone.now()
    post_movements(
        [Change(lines[pk].product_id, quantity, lines[pk].unit_cost) for pk, quantity in arrived.items()],
        kind=StockMovement.Kind.DELIVERY,
        user=user,
        purchase_order=order,
        at=moment,
    )
    for pk, quantity in arrived.items():
        lines[pk].received += quantity
        lines[pk].save(update_fields=["received"])
    finished = all(line.outstanding == 0 for line in lines.values())
    order.status = PurchaseOrder.Status.RECEIVED if finished else PurchaseOrder.Status.PARTIAL
    if finished:
        order.received_at = moment
    order.save(update_fields=["status", "received_at"])
    return order
