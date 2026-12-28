import random
import re
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from accounts.models import ShopSettings
from catalog.models import Category
from reports.charts import daily_bars, nice_step
from reports.figures import GROUPS, Figures, add_up, sales_by
from reports.periods import Period
from sales.services import checkout, refund

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def week(make_product, owner, staff):
    """Two sales on Monday, a refund on Wednesday."""
    ShopSettings(tax_rate=D(10)).save()
    tea = make_product(name="Tea", stock=50, cost="1.00", price="4.00", category=Category.objects.create(name="Drinks"))
    mug = make_product(name="Mug", stock=50, cost="3.00", price="10.00")
    monday = timezone.make_aware(datetime(2026, 3, 2, 12))
    first = checkout(user=staff, items=[(tea.pk, 5), (mug.pk, 1)], payment="card", at=monday)
    checkout(user=owner, items=[(tea.pk, 2)], at=monday)
    mug_line = first.lines.get(product=mug)
    refund(sale_id=first.pk, quantities={mug_line.pk: 1}, user=owner, at=monday + timedelta(days=2))
    return Period(monday.date(), monday.date() + timedelta(days=3))


def test_by_day_puts_refunds_on_their_own_day(week):
    rows = sales_by("day", week)
    assert [row.revenue for row in rows] == [D("38.00"), D("0.00"), D("-10.00"), D("0.00")]
    assert [row.profit for row in rows] == [D("28.00"), D("0.00"), D("-7.00"), D("0.00")]
    assert [row.items for row in rows] == [8, 0, -1, 0]


@pytest.mark.parametrize("group", ["day", "product", "category", "person", "payment", "tax"])
def test_every_view_has_the_same_total(week, group):
    total = add_up(sales_by(group, week))
    assert (total.revenue, total.tax, total.cost, total.items) == (D("28.00"), D("2.80"), D("7.00"), 7)
    assert total.margin == 75


def test_views_agree_to_the_cent_when_costs_have_parts_of_a_cent(make_product, owner):
    rng = random.Random(5)
    products = [
        make_product(stock=2000, cost=f"0.{rng.randrange(10_000):04d}", price="1.99", category=category)
        for category in [*(Category.objects.create(name=name) for name in "ABCDE"), None] * 5
    ]
    today = timezone.localdate()
    for day in range(6):
        for _ in range(8):
            basket = [(product.pk, rng.randint(1, 9)) for product in rng.sample(products, 4)]
            at = timezone.make_aware(datetime.combine(today - timedelta(days=day), datetime.min.time()))
            checkout(user=owner, items=basket, at=at)
    period = Period(today - timedelta(days=5), today)
    totals = {group: add_up(sales_by(group, period)) for group in GROUPS}
    assert len({(total.revenue, total.cost, total.profit) for total in totals.values()}) == 1, totals
    for row in sales_by("product", period):
        assert row.revenue == row.cost + row.profit


def test_two_products_with_one_name_stay_two_rows(make_product, owner):
    small = make_product(name="Candle", stock=5, price="3.00")
    large = make_product(name="Candle", stock=5, price="7.00")
    checkout(user=owner, items=[(small.pk, 1), (large.pk, 1), (make_product(name="Mug", stock=1).pk, 1)])
    today = timezone.localdate()
    rows = {row.label: row.revenue for row in sales_by("product", Period(today, today))}
    assert rows == {f"Candle ({small.sku})": D("3.00"), f"Candle ({large.sku})": D("7.00"), "Mug": D("2.00")}


def test_by_tax_rate(make_product, owner):
    ShopSettings(tax_rate=D("17.5")).save()
    lamp = make_product(stock=5, price="10.00")
    book = make_product(stock=5, price="8.00", tax_rate=D(0))
    sale = checkout(user=owner, items=[(lamp.pk, 2), (book.pk, 1)])
    refund(sale_id=sale.pk, quantities={sale.lines.get(product=lamp).pk: 1}, user=owner)
    today = timezone.localdate()
    rows = {row.label: (row.revenue, row.tax) for row in sales_by("tax", Period(today, today))}
    assert rows == {"17.5%": (D("10.00"), D("1.75")), "0%": (D("8.00"), D("0.00"))}


def test_groups(week):
    products = {row.label: row.items for row in sales_by("product", week)}
    assert products == {"Tea": 7, "Mug": 0}
    assert {row.label for row in sales_by("category", week)} == {"Drinks", "No category"}
    assert {row.label: row.revenue for row in sales_by("person", week)} == {"sam": D("20.00"), "olive": D("8.00")}
    assert {row.label for row in sales_by("payment", week)} == {"Card", "Cash"}


def test_goods_thrown_away_still_cost_money(make_product, owner):
    mug = make_product(stock=5, cost="3.00", price="10.00")
    sale = checkout(user=owner, items=[(mug.pk, 1)])
    refund(sale_id=sale.pk, quantities={sale.lines.get().pk: 1}, user=owner, restock=False)
    today = timezone.localdate()
    assert add_up(sales_by("day", Period(today, today))).profit == D("-3.00")


def test_a_day_is_a_day_in_the_shops_time_zone(make_product, owner, settings):
    settings.TIME_ZONE = "Asia/Karachi"  # UTC+5
    timezone.get_default_timezone.cache_clear()
    try:
        tea = make_product(stock=5)
        late = datetime(2026, 3, 1, 20, tzinfo=timezone.get_fixed_timezone(0))  # already 2 March in Karachi
        checkout(user=owner, items=[(tea.pk, 1)], at=late)
        rows = sales_by("day", Period(datetime(2026, 3, 1).date(), datetime(2026, 3, 2).date()))
        assert [row.items for row in rows] == [0, 1]
    finally:
        timezone.get_default_timezone.cache_clear()


def test_sales_report_page_and_export(as_owner, week):
    dates = {"from": week.first.isoformat(), "to": week.last.isoformat()}
    page = as_owner.get("/reports/sales", {**dates, "by": "product"})
    assert b"$28.00" in page.content
    export = as_owner.get("/reports/sales", {**dates, "format": "csv"}).content.decode("utf-8-sig")
    assert export.splitlines()[0:2] == ["day,items,revenue,tax,cost,profit", "2026-03-02,8,38.00,3.80,10.00,28.00"]


@pytest.mark.parametrize("dates", ["from=x&to=y", "from=9999-12-31&to=0001-01-01", "from=2000-01-01", "by=nonsense"])
def test_odd_dates_do_not_break_a_report(as_owner, dates):
    assert as_owner.get(f"/reports/sales?{dates}").status_code == 200


def test_stock_report_finds_slow_stock(as_owner, owner, make_product):
    old = timezone.now() - timedelta(days=90)
    make_product(name="Dusty lamp", stock=3, created_at=old)
    sold = make_product(name="Popular pen", stock=3, created_at=old)
    make_product(name="Brand new", stock=3)
    checkout(user=owner, items=[(sold.pk, 1)])
    page = as_owner.get("/reports/stock?show=slow").content
    assert b"Dusty lamp" in page
    assert b"Popular pen" not in page
    assert b"Brand new" not in page
    assert b"T-002" in as_owner.get("/reports/stock?format=csv").content


def test_movement_export(as_owner, make_product):
    make_product(stock=3)
    lines = as_owner.get("/movements?format=csv&kind=opening").content.decode("utf-8-sig").splitlines()
    assert len(lines) == 2
    assert "Opening stock,3,3,1.0000,olive" in lines[1]


@pytest.mark.parametrize(("top", "step"), [("0", 1), ("3", 1), ("38", 10), ("401", 200), ("0.4", D("0.1"))])
def test_chart_steps_are_round(top, step):
    assert nice_step(D(top)) == step


def test_bars_stay_inside_the_chart():
    day = datetime(2026, 1, 1).date()
    rows = [Figures(label=day, revenue=D(value)) for value in ("0", "-5", "120", "87.5")]
    chart = daily_bars(rows)
    assert [bool(bar["path"]) for bar in chart["bars"]] == [False, False, True, True]
    assert float(chart["grid"][-1]["y"]) == chart["top"]
    heights = [float(number) for bar in chart["bars"] for number in re.findall(r"V([\d.]+)Q", bar["path"])]
    assert min(heights) >= chart["top"]
    labels = [line["label"] for line in chart["grid"]]
    assert labels == ["0", "50", "100", "150"]
