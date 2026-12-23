from datetime import timedelta

from django.shortcuts import render
from django.utils import timezone

from accounts.permissions import owner_required
from catalog.csvio import csv_response
from catalog.models import Product
from catalog.money import round_money
from purchasing.models import PurchaseOrder
from sales.models import Sale

from . import figures
from .charts import daily_bars
from .periods import Period

SLOW_AFTER_DAYS = 60


def home(request):
    today = timezone.localdate()
    day = Period(today, today)
    low = Product.objects.low().select_related("category").order_by("on_hand", "name")
    context = {
        "today": today,
        "low": low[:8],
        "low_count": low.count(),
        "waiting": PurchaseOrder.objects.filter(status__in=PurchaseOrder.OPEN).select_related("supplier")[:5],
    }
    if not request.user.is_owner:
        context["my_sales"] = figures.sale_count(day, cashier=request.user)
        context["recent"] = Sale.objects.filter(cashier=request.user)[:5]
        return render(request, "reports/home_staff.html", context)
    fortnight = Period(today - timedelta(days=13), today)
    days = figures.sales_by("day", fortnight)
    context.update(
        {
            "day": days[-1],
            "sale_count": figures.sale_count(day),
            "stock": figures.stock_totals(),
            "chart": daily_bars(days),
            "best": figures.sales_by("product", fortnight)[:8],
        }
    )
    return render(request, "reports/home_owner.html", context)


@owner_required
def sales_report(request):
    period = Period.from_request(request, default_days=30)
    group = request.GET.get("by", "day")
    if group not in figures.GROUPS:
        group = "day"
    rows = figures.sales_by(group, period)
    title = figures.GROUPS[group][0]
    if request.GET.get("format") == "csv":
        return csv_response(
            f"sales-by-{group}-{period.slug}.csv",
            [title.lower(), "items", "revenue", "tax", "cost", "profit"],
            ([str(r.label), r.items, r.revenue, r.tax, r.cost, r.profit] for r in rows),
        )
    return render(
        request,
        "reports/sales.html",
        {
            "period": period,
            "group": group,
            "groups": [(key, value[0]) for key, value in figures.GROUPS.items()],
            "title": title,
            "rows": rows[::-1] if group == "day" else rows,
            "total": figures.add_up(rows),
            "sale_count": figures.sale_count(period),
            "chart": daily_bars(rows if group == "day" else figures.sales_by("day", period)),
        },
    )


@owner_required
def stock_report(request):
    rows = figures.stock_report()
    cutoff = timezone.now() - timedelta(days=SLOW_AFTER_DAYS)
    slow = request.GET.get("show") == "slow"
    if slow:
        rows = [row for row in rows if (row.last_sold or row.created_at) < cutoff]
    if request.GET.get("format") == "csv":
        return csv_response(
            "slow-stock.csv" if slow else "stock-value.csv",
            ["sku", "product", "category", "in_stock", "average_cost", "cost_value", "shelf_value", "last_sold"],
            (
                [
                    row.sku,
                    row.name,
                    row.category.name if row.category else "",
                    row.on_hand,
                    row.average_cost,
                    round_money(row.cost_value),
                    round_money(row.shelf_value),
                    timezone.localtime(row.last_sold).date() if row.last_sold else "",
                ]
                for row in rows
            ),
        )
    return render(
        request,
        "reports/stock.html",
        {"rows": rows, "slow": slow, "days": SLOW_AFTER_DAYS, "totals": figures.stock_totals()},
    )
