"""The numbers behind the dashboard and the reports.

Sales count on the day they were made and refunds on the day they were given, so a closed
day never changes afterwards. Revenue is without tax. Profit is revenue minus what the
goods cost at the time of the sale.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Case, Count, DecimalField, F, Max, Sum, Value, When
from django.db.models.functions import Coalesce, TruncDate

from catalog.models import Product
from catalog.money import round_money
from sales.models import Payment, RefundLine, Sale, SaleLine

GROUPS = {
    "day": ("Day", TruncDate("sale__created_at"), TruncDate("refund__created_at")),
    "product": ("Product", F("product_id"), F("sale_line__product_id")),
    "category": (
        "Category",
        Coalesce("product__category__name", Value("No category")),
        Coalesce("sale_line__product__category__name", Value("No category")),
    ),
    "person": ("Person", F("sale__cashier__username"), F("refund__sale__cashier__username")),
    "tax": ("Tax rate", F("tax_rate"), F("sale_line__tax_rate")),
    "payment": ("Payment", F("sale__payment"), F("refund__sale__payment")),
}
MONEY = DecimalField(max_digits=18, decimal_places=4)


@dataclass
class Figures:
    label: object = ""
    items: int = 0
    revenue: Decimal = Decimal(0)
    tax: Decimal = Decimal(0)
    # Costs have parts of a cent. They are kept until the end, so every view adds up to the same total.
    exact_cost: Decimal = Decimal(0)

    @property
    def cost(self):
        return round_money(self.exact_cost)

    @property
    def profit(self):
        return self.revenue - self.cost

    @property
    def takings(self):
        return self.revenue + self.tax

    @property
    def margin(self):
        return None if self.revenue <= 0 else round(self.profit / self.revenue * 100)

    def add(self, row, sign):
        self.items += sign * row["items"]
        self.revenue += sign * round_money(row["paid"] - row["tax_part"])
        self.tax += sign * round_money(row["tax_part"])
        self.exact_cost += sign * Decimal(row["cost"])


def _product_labels(ids):
    """Two products can share a name. Those get their SKU as well, and stay two rows."""
    products = Product.objects.in_bulk(ids)
    shared = Counter(product.name for product in products.values())
    return {
        pk: f"{product.name} ({product.sku})" if shared[product.name] > 1 else product.name
        for pk, product in products.items()
    }


def sales_by(group, period):
    """Figures for each day, product, category, person or payment type, refunds taken off."""
    _title, sale_key, refund_key = GROUPS[group]
    sold = (
        SaleLine.objects.filter(sale__created_at__gte=period.start, sale__created_at__lt=period.end)
        .order_by()
        .annotate(key=sale_key)
        .values("key")
        .annotate(
            items=Sum("quantity"),
            paid=Sum("total"),
            tax_part=Sum("tax"),
            cost=Sum(F("unit_cost") * F("quantity"), output_field=MONEY),
        )
    )
    # Goods that went back on the shelf give their cost back. Goods thrown away don't.
    cost_back = Case(
        When(refund__restocked=True, then=F("sale_line__unit_cost") * F("quantity")),
        default=Value(Decimal(0)),
        output_field=MONEY,
    )
    returned = (
        RefundLine.objects.filter(refund__created_at__gte=period.start, refund__created_at__lt=period.end)
        .order_by()
        .annotate(key=refund_key)
        .values("key")
        .annotate(
            items=Sum("quantity"),
            paid=Sum("total"),
            tax_part=Sum("tax"),
            cost=Sum(cost_back, output_field=MONEY),
        )
    )
    result = defaultdict(Figures)
    for rows, sign in ((sold, 1), (returned, -1)):
        for row in rows:
            result[row["key"]].add(row, sign)
    if group == "day":
        for day in period.days:
            result.setdefault(day, Figures())
    labels = {}
    if group == "product":
        labels = _product_labels(result)
    elif group == "payment":
        labels = dict(Payment.choices)
    elif group == "tax":
        labels = {rate: f"{rate.normalize():f}%" for rate in result}
    for key, figures in result.items():
        figures.label = labels.get(key, key)
    if group == "day":
        return [result[day] for day in sorted(result)]
    return sorted(result.values(), key=lambda figures: (-figures.revenue, str(figures.label)))


def add_up(rows):
    total = Figures(label="Total")
    for row in rows:
        total.items += row.items
        total.revenue += row.revenue
        total.tax += row.tax
        total.exact_cost += row.exact_cost
    return total


def sale_count(period, **filters):
    return Sale.objects.filter(created_at__gte=period.start, created_at__lt=period.end, **filters).count()


def stock_report():
    return (
        Product.objects.filter(on_hand__gt=0)
        .select_related("category", "supplier")
        .annotate(
            cost_value=F("on_hand") * F("average_cost"),
            shelf_value=F("on_hand") * F("price"),
            last_sold=Max("sale_lines__sale__created_at"),
        )
        .order_by("-cost_value", "name")
    )


def stock_totals():
    row = Product.objects.aggregate(
        cost=Sum(F("on_hand") * F("average_cost"), output_field=MONEY),
        shelf=Sum(F("on_hand") * F("price"), output_field=MONEY),
        units=Sum("on_hand"),
        products=Count("id"),
    )
    return {key: value or 0 for key, value in row.items()}
