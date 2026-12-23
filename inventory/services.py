"""The only place that changes stock.

Every change goes through post_movements(), which

1. locks the product rows, always in the same order, so two changes to one product
   queue up and two baskets can't deadlock;
2. reads the stock figure *after* it has the lock;
3. refuses the whole batch if any product would go below zero;
4. writes the new figure and a ledger line in the same transaction.
"""

from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from catalog.models import Product

from .models import StockMovement

COST_STEP = Decimal("0.0001")


class StockError(Exception):
    """A stock change that can't be made. The message is safe to show to the person."""


class NotEnoughStock(StockError):
    def __init__(self, shortages):
        self.shortages = shortages  # [(product, wanted)]
        parts = [f"{product.name}: {wanted} wanted, {product.on_hand} in stock" for product, wanted in shortages]
        super().__init__("Not enough stock. " + "; ".join(parts) + ".")


class CountIsStale(StockError):
    pass


@dataclass(frozen=True)
class Change:
    product_id: int
    quantity: int
    unit_cost: Decimal | None = None  # what it cost, for stock coming in


def lock_products(product_ids):
    """Lock products and return them fresh, keyed by id. Call this inside a transaction."""
    ids = set(product_ids)
    # On PostgreSQL this is SELECT ... FOR NO KEY UPDATE. Plain FOR UPDATE would also block
    # new rows that point at the product, such as a line on a purchase order, and those two
    # can deadlock. On SQLite the transaction already holds the write lock (see
    # transaction_mode in the settings).
    rows = Product.objects.select_for_update(no_key=True).filter(pk__in=ids).order_by("pk")
    found = {product.pk: product for product in rows}
    if len(found) != len(ids):
        raise StockError("One of the products no longer exists.")
    return found


def _new_average_cost(product, quantity, unit_cost):
    """Weighted average: stock already here keeps its cost, new stock brings its own."""
    value = product.average_cost * product.on_hand + unit_cost * quantity
    return (value / (product.on_hand + quantity)).quantize(COST_STEP, rounding=ROUND_HALF_UP)


@transaction.atomic
def post_movements(changes, *, kind, user, note="", sale=None, purchase_order=None, at=None):
    """Apply several stock changes, or none of them. Returns the ledger lines."""
    changes = [change for change in changes if change.quantity]
    products = lock_products(change.product_id for change in changes)

    # Add up per product first, so one product on two lines can't slip past the check.
    wanted = defaultdict(int)
    for change in changes:
        wanted[change.product_id] += change.quantity
    shortages = [(products[pk], -total) for pk, total in wanted.items() if products[pk].on_hand + total < 0]
    if shortages:
        raise NotEnoughStock(shortages)

    lines = []
    # Stock coming in goes first, so the running balance never dips below zero.
    for change in sorted(changes, key=lambda change: change.quantity < 0):
        product = products[change.product_id]
        if change.quantity > 0 and change.unit_cost is not None:
            product.average_cost = _new_average_cost(product, change.quantity, change.unit_cost)
        product.on_hand += change.quantity
        lines.append(
            StockMovement(
                product=product,
                kind=kind,
                quantity=change.quantity,
                balance=product.on_hand,
                unit_cost=product.average_cost if change.unit_cost is None else change.unit_cost,
                note=note,
                sale=sale,
                purchase_order=purchase_order,
                user=user,
                at=at or timezone.now(),
            )
        )
    for product in products.values():
        Product.objects.filter(pk=product.pk).update(on_hand=product.on_hand, average_cost=product.average_cost)
    return StockMovement.objects.bulk_create(lines)


REMOVALS = (StockMovement.Kind.DAMAGED, StockMovement.Kind.LOST, StockMovement.Kind.OWN_USE)


def adjust(product, *, kind, quantity, user, note="", at=None):
    """Take out damaged, lost or used stock, or put back stock that turned up."""
    if quantity <= 0:
        raise StockError("Enter a quantity of 1 or more.")
    if kind in REMOVALS:
        quantity = -quantity
    elif kind != StockMovement.Kind.FOUND:
        raise StockError("Choose a reason.")
    return post_movements([Change(product.pk, quantity)], kind=kind, user=user, note=note, at=at)[0]


@transaction.atomic
def record_count(product, *, counted, seen, user, note=""):
    """Set stock to what was counted on the shelf.

    ``seen`` is the figure the person had on screen. If a sale came in between counting and
    saving, the count is out of date, so it is refused rather than wiping out that sale.
    """
    if counted < 0:
        raise StockError("A count can't be below zero.")
    current = lock_products([product.pk])[product.pk]
    if current.on_hand != seen:
        raise CountIsStale(
            f"Stock of {current.name} changed from {seen} to {current.on_hand} while you were counting. "
            "Check the shelf and save again."
        )
    if counted == current.on_hand:
        return None
    change = Change(product.pk, counted - current.on_hand)
    return post_movements([change], kind=StockMovement.Kind.COUNT, user=user, note=note)[0]


def find_mismatches():
    """Products whose stock figure doesn't match their ledger. Always empty unless there's a bug."""
    totals = dict(StockMovement.objects.values_list("product").annotate(Sum("quantity")).order_by())
    problems = []
    for product in Product.objects.order_by("pk"):
        ledger = totals.get(product.pk, 0)
        if ledger != product.on_hand:
            problems.append((product, ledger, f"stock says {product.on_hand}, ledger adds up to {ledger}"))
            continue
        running = 0
        for quantity, balance in product.movements.order_by("pk").values_list("quantity", "balance"):
            running += quantity
            if running != balance:
                problems.append((product, ledger, f"the running balance breaks at {balance}, expected {running}"))
                break
    return problems
