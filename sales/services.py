"""Selling and refunding. Money is worked out here, never taken from the browser."""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import ShopSettings
from catalog.money import ZERO, round_money, share_out
from inventory.models import StockMovement
from inventory.services import Change, NotEnoughStock, lock_products, post_movements

from .models import Payment, Refund, RefundLine, Sale, SaleLine

MAX_LINES = 200
MAX_QUANTITY = 9999
MAX_AMOUNT = 10**9


class SaleError(Exception):
    """A sale or refund that can't go through. The message is safe to show to the person."""


class PriceChanged(SaleError):
    pass


@dataclass(frozen=True)
class Totals:
    subtotal: Decimal
    discount: Decimal
    tax: Decimal
    total: Decimal
    line_discounts: list
    line_taxes: list
    line_totals: list


def work_out(amounts, *, discount_percent, tax_rates, tax_included):
    """Totals for a basket whose lines cost ``amounts`` and are taxed at ``tax_rates``.

    The line figures add up to the totals exactly. Tax is worked out and rounded once for each
    rate, the way a tax return asks for it, and then shared between that rate's lines.
    """
    subtotal = sum(amounts, ZERO)
    discount = round_money(subtotal * discount_percent / 100)
    line_discounts = share_out(discount, amounts)
    nets = [amount - part for amount, part in zip(amounts, line_discounts, strict=True)]
    net = subtotal - discount

    line_taxes = [ZERO] * len(nets)
    for rate in set(tax_rates):
        places = [index for index, other in enumerate(tax_rates) if other == rate]
        taxed = [nets[index] for index in places]
        tax = round_money(sum(taxed) * rate / (100 + rate if tax_included else 100))
        for index, part in zip(places, share_out(tax, taxed), strict=True):
            line_taxes[index] = part
    tax = sum(line_taxes, ZERO)

    if tax_included:
        line_totals, total = nets, net
    else:
        line_totals = [amount + part for amount, part in zip(nets, line_taxes, strict=True)]
        total = net + tax
    return Totals(subtotal, discount, tax, total, line_discounts, line_taxes, line_totals)


def _merge(items):
    basket = defaultdict(int)
    for product_id, quantity in items:
        if quantity < 1:
            raise SaleError("Every quantity must be 1 or more.")
        basket[product_id] += quantity
    if not basket:
        raise SaleError("The basket is empty.")
    if len(basket) > MAX_LINES or max(basket.values()) > MAX_QUANTITY:
        raise SaleError("That basket is too big. Split it into smaller sales.")
    return dict(basket)


def _sale_already_made(key, user, basket):
    sale = Sale.objects.filter(checkout_key=key).first()
    if sale is None:
        return None
    if sale.cashier_id != user.pk:
        raise SaleError("This basket was already used by someone else. Start a new sale.")
    # The first answer got lost and the basket was changed since. Don't pass off the old
    # sale as the new basket.
    if basket != dict(sale.lines.values_list("product_id", "quantity")):
        raise SaleError(f"This basket was already sold as {sale.number}. Clear it, then ring up anything extra.")
    return sale


def checkout(
    *,
    user,
    items,
    key=None,
    payment=Payment.CASH,
    discount_percent=ZERO,
    cash_received=None,
    expected_total=None,
    at=None,
):
    """Sell a basket: ``items`` is a list of (product id, quantity).

    Either the sale, its lines, the stock change and the ledger lines are all saved, or
    nothing is. Calling this twice with one ``key`` makes one sale.
    """
    key = key or uuid.uuid4()
    basket = _merge(items)
    try:
        return _checkout(user, basket, key, payment, discount_percent, cash_received, expected_total, at)
    except IntegrityError:
        # Another request saved this key between our check and our insert.
        if sale := _sale_already_made(key, user, basket):
            return sale
        raise


@transaction.atomic
def _checkout(user, basket, key, payment, discount_percent, cash_received, expected_total, at):
    products = lock_products(basket)
    # Look for the key only once we hold the locks: a double-click waits here for the
    # first request to finish, and then finds the sale it made.
    if sale := _sale_already_made(key, user, basket):
        return sale

    shop = ShopSettings.load()
    if payment not in Payment.values:
        raise SaleError("Choose how the customer is paying.")
    if not ZERO <= discount_percent <= 100:
        raise SaleError("A discount is between 0 and 100 percent.")
    if discount_percent > shop.staff_discount_limit and not user.is_owner:
        limit = f"{shop.staff_discount_limit.normalize():f}"
        raise SaleError(f"Staff can give up to {limit}% off. Ask an owner for more.")
    for product in products.values():
        if not product.is_active:
            raise SaleError(f"{product.name} is no longer for sale.")
    shortages = [(products[pk], wanted) for pk, wanted in basket.items() if products[pk].on_hand < wanted]
    if shortages:
        raise NotEnoughStock(shortages)

    amounts = [products[pk].price * quantity for pk, quantity in basket.items()]
    if sum(amounts) >= MAX_AMOUNT:
        raise SaleError("That basket is too big. Split it into smaller sales.")
    tax_rates = [products[pk].tax_rate_in(shop) for pk in basket]
    totals = work_out(
        amounts,
        discount_percent=discount_percent,
        tax_rates=tax_rates,
        tax_included=shop.prices_include_tax,
    )
    if expected_total is not None and expected_total != totals.total:
        raise PriceChanged(
            "A price or a tax rate changed while this basket was open. "
            f"The total is now {totals.total}, not {expected_total}. "
            "Check it with the customer, then take payment again."
        )
    if payment != Payment.CASH:
        cash_received = None
    elif cash_received is not None and cash_received < totals.total:
        raise SaleError(f"The cash received is less than the total of {totals.total}.")

    sale = Sale.objects.create(
        checkout_key=key,
        cashier=user,
        created_at=at or timezone.now(),
        payment=payment,
        subtotal=totals.subtotal,
        discount_percent=discount_percent,
        discount=totals.discount,
        tax_rate=shop.tax_rate,
        tax_included=shop.prices_include_tax,
        tax=totals.tax,
        total=totals.total,
        cash_received=cash_received,
    )
    SaleLine.objects.bulk_create(
        SaleLine(
            sale=sale,
            product=products[pk],
            name=products[pk].name,
            sku=products[pk].sku,
            quantity=quantity,
            unit_price=products[pk].price,
            unit_cost=products[pk].average_cost,
            discount=totals.line_discounts[index],
            tax_rate=tax_rates[index],
            tax=totals.line_taxes[index],
            total=totals.line_totals[index],
        )
        for index, (pk, quantity) in enumerate(basket.items())
    )
    post_movements(
        [Change(pk, -quantity) for pk, quantity in basket.items()],
        kind=StockMovement.Kind.SALE,
        user=user,
        sale=sale,
        at=sale.created_at,
    )
    return sale


def _part(amount, line, extra):
    """The share of a line's ``amount`` for ``extra`` more returned items.

    Taken from running totals, so returning a line one item at a time gives back exactly
    what was paid for it.
    """
    before = round_money(amount * line.returned / line.quantity)
    after = round_money(amount * (line.returned + extra) / line.quantity)
    return after - before


@transaction.atomic
def refund(*, sale_id, quantities, user, restock=True, reason="", key=None, at=None):
    """Refund part or all of a sale: ``quantities`` maps sale line ids to how many came back."""
    if not user.is_owner:
        raise SaleError("Only an owner can give refunds.")
    # Locking the sale makes two refunds of it take turns.
    sale = Sale.objects.select_for_update(no_key=True).get(pk=sale_id)
    if key and (done := Refund.objects.filter(refund_key=key, sale=sale).first()):
        return done
    wanted = {pk: quantity for pk, quantity in quantities.items() if quantity}
    if not wanted:
        raise SaleError("Enter how many items came back.")
    lines = {line.pk: line for line in sale.lines.filter(pk__in=wanted)}
    if len(lines) != len(wanted):
        raise SaleError("Those items aren't part of this sale.")

    rows, changes = [], []
    for pk, quantity in wanted.items():
        line = lines[pk]
        if not 0 < quantity <= line.returnable:
            raise SaleError(f"{line.name}: {line.returnable} left to refund, not {quantity}.")
        rows.append(
            RefundLine(
                sale_line=line,
                quantity=quantity,
                tax=_part(line.tax, line, quantity),
                total=_part(line.total, line, quantity),
            )
        )
        changes.append(Change(line.product_id, quantity, line.unit_cost))

    made = Refund.objects.create(
        refund_key=key or uuid.uuid4(),
        sale=sale,
        user=user,
        reason=reason,
        restocked=restock,
        total=sum((row.total for row in rows), ZERO),
        created_at=at or timezone.now(),
    )
    for row in rows:
        row.refund = made
        row.sale_line.returned += row.quantity
        row.sale_line.save(update_fields=["returned"])
    RefundLine.objects.bulk_create(rows)
    if restock:
        post_movements(
            changes,
            kind=StockMovement.Kind.RETURN,
            user=user,
            sale=sale,
            note=reason,
            at=made.created_at,
        )
    return made
