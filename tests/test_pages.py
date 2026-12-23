import re

import pytest
from django.core.management import CommandError, call_command

from accounts.models import User
from catalog.models import Category, Product
from inventory.services import find_mismatches
from purchasing.models import PurchaseOrder, Supplier
from sales.models import Refund, Sale

pytestmark = pytest.mark.django_db


def test_demo_shop(client, capsys):
    """The demo runs weeks of trading through the real services, so it is a good test of them too."""
    call_command("seed_demo", password="demo-pass-1234")
    assert find_mismatches() == []
    assert Refund.objects.exists()
    assert Product.objects.low().exists()
    owner_pages = [
        "/", "/products", "/products?show=low&q=a", "/products?show=out", "/products?category=1", "/sales", "/orders",
        "/reorder", "/movements?kind=sale", "/movements?page=2", "/reports/sales?by=product", "/reports/stock",
        f"/sales/{Refund.objects.first().sale_id}", f"/orders/{PurchaseOrder.objects.first().pk}", "/sell",
    ]  # fmt: skip
    client.force_login(User.objects.get(username="owner"))
    for url in owner_pages:
        assert client.get(url).status_code == 200, url
    client.force_login(User.objects.get(username="staff"))
    for url in ("/", "/products", "/sales", "/orders", "/sell"):
        assert client.get(url).status_code == 200, url
    with pytest.raises(CommandError, match="empty one"):
        call_command("seed_demo")


def test_an_empty_shop_works_too(as_owner):
    for url in ("/", "/products", "/sales", "/orders", "/reorder", "/movements", "/reports/sales", "/reports/stock"):
        assert as_owner.get(url).status_code == 200, url


def test_no_page_needs_inline_code(as_owner, make_product):
    """The content security policy blocks inline scripts and styles, so none may creep in."""
    product = make_product(stock=3)
    for url in ("/", "/sell", f"/products/{product.pk}", "/reports/sales", "/products/import", "/orders"):
        answer = as_owner.get(url)
        assert "script-src 'self'" in answer.headers["Content-Security-Policy"]
        page = answer.content.decode()
        assert not re.search(r"<script(?![^>]*\bsrc=)|\son\w+=|\sstyle=|<style", page), url


def test_names_are_escaped(as_owner, make_product):
    product = make_product(name="<script>alert(1)</script>", stock=1)
    for url in ("/products", f"/products/{product.pk}", "/movements"):
        assert b"<script>alert" not in as_owner.get(url).content


PRODUCT = {"name": "Tea", "sku": "TEA", "price": "2.50", "reorder_level": 2, "target_stock": 10, "is_active": "on"}


def test_adding_and_editing_a_product(as_owner):
    as_owner.post("/products/new", {**PRODUCT, "opening_stock": 6, "opening_cost": "1.10"})
    tea = Product.objects.get()
    assert (tea.on_hand, str(tea.average_cost)) == (6, "1.1000")
    twin = {**PRODUCT, "sku": "tea", "opening_stock": 0, "opening_cost": 0}
    assert b"Another product has this SKU" in as_owner.post("/products/new", twin).content
    as_owner.post(f"/products/{tea.pk}/edit", {**PRODUCT, "price": "2.75"})
    tea.refresh_from_db()
    assert (str(tea.price), tea.on_hand) == ("2.75", 6)


def test_categories(as_owner, make_product):
    as_owner.post("/categories", {"name": "Drinks"})
    assert b"already exists" in as_owner.post("/categories", {"name": "DRINKS"}).content
    drinks = Category.objects.get()
    as_owner.post(f"/categories/{drinks.pk}", {"name": "Hot drinks"})
    product = make_product(category=drinks)
    page = as_owner.post(f"/categories/{drinks.pk}/delete", follow=True)
    assert b"Hot drinks still has products" in page.content
    Product.objects.filter(pk=product.pk).update(category=None)
    as_owner.post(f"/categories/{drinks.pk}/delete")
    assert not Category.objects.exists()


def test_suppliers_and_reorder(as_owner, make_product):
    as_owner.post("/suppliers/new", {"name": "Acme", "email": "hello@acme.example"})
    supplier = Supplier.objects.get()
    assert b"hello@acme.example" in as_owner.get("/suppliers").content
    page = as_owner.post(f"/reorder/{supplier.pk}", follow=True)
    assert b"needs ordering right now" in page.content
    make_product(name="Tea", supplier=supplier, reorder_level=3)
    assert b"Draft an order" in as_owner.get("/reorder").content
    page = as_owner.post(f"/reorder/{supplier.pk}", follow=True)
    assert b"is ready to check" in page.content


def test_health_check(client):
    assert client.get("/healthz").content == b"ok"


def test_searching_sales_by_number(as_owner, owner, make_product):
    from sales.services import checkout

    sale = checkout(user=owner, items=[(make_product(stock=1).pk, 1)])
    assert Sale.objects.count() == 1
    for text in (sale.number, sale.number.lower(), str(sale.pk)):
        assert f'href="/sales/{sale.pk}"'.encode() in as_owner.get("/sales", {"q": text}).content
    assert as_owner.get("/sales", {"q": "9" * 30}).status_code == 200
