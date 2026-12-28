"""Who may open what.

Every address in the app has to be listed here. A new page that nobody thought about
fails test_every_address_is_listed until someone decides who it is for.
"""

import uuid
from decimal import Decimal

import pytest
from django.urls import URLPattern, get_resolver, reverse

from accounts.models import User
from catalog.models import Category
from purchasing.models import PurchaseLine, PurchaseOrder, Supplier
from purchasing.services import place
from sales.models import Refund, Sale
from sales.services import checkout

pytestmark = pytest.mark.django_db

ANYONE = {"healthz", "login"}
STAFF_AND_OWNER = {
    "home",
    "logout",
    "products",
    "product",
    "sell",
    "sell_search",
    "sell_checkout",
    "sales",
    "sale",
    "orders",
    "order",
    "order_receive",
}
OWNER_ONLY = {
    "people",
    "person_new",
    "person_edit",
    "shop_settings",
    "product_new",
    "product_edit",
    "product_export",
    "product_import",
    "product_import_confirm",
    "categories",
    "category_edit",
    "category_delete",
    "movements",
    "stock_adjust",
    "suppliers",
    "supplier_new",
    "supplier_edit",
    "order_new",
    "order_lines",
    "order_place",
    "order_cancel",
    "order_close",
    "reorder",
    "reorder_draft",
    "sale_refund",
    "sales_report",
    "stock_report",
}


def all_names(patterns):
    for pattern in patterns:
        if isinstance(pattern, URLPattern):
            yield pattern.name
        else:
            yield from all_names(pattern.url_patterns)


@pytest.fixture
def shop(make_product, owner, staff):
    supplier = Supplier.objects.create(name="Acme")
    category = Category.objects.create(name="Tea")
    # A cost that can't be confused with anything else on a page.
    product = make_product(
        name="Green tea", stock=20, cost="87.61", price="99.00", category=category, supplier=supplier, reorder_level=50
    )
    order = PurchaseOrder.objects.create(supplier=supplier, created_by=owner)
    PurchaseLine.objects.create(order=order, product=product, quantity=3, unit_cost=Decimal("87.61"))
    place(order.pk)
    sale = checkout(user=staff, items=[(product.pk, 1)])
    keys = {
        "person_edit": staff.pk,
        "product": product.pk,
        "product_edit": product.pk,
        "stock_adjust": product.pk,
        "category_edit": category.pk,
        "category_delete": category.pk,
        "supplier_edit": supplier.pk,
        "reorder_draft": supplier.pk,
        "sale": sale.pk,
        "sale_refund": sale.pk,
    }
    keys |= dict.fromkeys(
        ("order", "order_lines", "order_place", "order_cancel", "order_close", "order_receive"), order.pk
    )
    return lambda name: reverse(name, args=[keys[name]] if name in keys else [])


def test_every_address_is_listed():
    names = list(all_names(get_resolver().url_patterns))
    assert len(names) == len(set(names))
    assert set(names) == ANYONE | STAFF_AND_OWNER | OWNER_ONLY


@pytest.mark.parametrize("name", sorted(STAFF_AND_OWNER | OWNER_ONLY))
def test_signed_out_visitors_are_sent_to_sign_in(client, shop, name):
    for method in (client.get, client.post):
        answer = method(shop(name))
        assert answer.status_code == 302, name
        assert answer.url.startswith("/login")


@pytest.mark.parametrize("name", sorted(OWNER_ONLY))
def test_staff_cannot_open_owner_pages(client, shop, staff, name):
    client.force_login(staff)
    for method in (client.get, client.post):
        assert method(shop(name)).status_code == 403, name


@pytest.mark.parametrize("name", sorted(STAFF_AND_OWNER - {"logout", "sell_checkout", "order_receive"}))
def test_staff_pages_open_and_never_show_a_cost(client, shop, staff, name):
    client.force_login(staff)
    answer = client.get(shop(name))
    assert answer.status_code == 200
    assert b"87.61" not in answer.content
    assert b"cost" not in answer.content.lower()


@pytest.mark.parametrize("name", sorted(STAFF_AND_OWNER | OWNER_ONLY))
def test_owners_can_open_everything(client, shop, owner, name):
    client.force_login(owner)
    # 405 means the address only takes a form being sent, and the owner got past the lock.
    assert client.get(shop(name)).status_code in (200, 405), name


def test_staff_see_only_their_own_sales(client, shop, staff, owner, make_product):
    theirs = Sale.objects.get()
    other = checkout(user=owner, items=[(make_product(stock=1).pk, 1)])
    client.force_login(staff)
    page = client.get("/sales").content.decode()
    assert theirs.number in page
    assert other.number not in page
    assert other.number not in client.get("/sales", {"q": other.number}).content.decode().replace(
        f'value="{other.number}"', ""
    )
    assert client.get(f"/sales/{other.pk}").status_code == 403


def test_staff_see_only_open_orders(client, staff, owner):
    draft = PurchaseOrder.objects.create(supplier=Supplier.objects.create(name="Acme"), created_by=owner)
    client.force_login(staff)
    assert draft.number.encode() not in client.get("/orders").content
    assert client.get(f"/orders/{draft.pk}").status_code == 403


def test_staff_cannot_refund_by_sending_the_form(client, shop, staff):
    client.force_login(staff)
    line = Sale.objects.get().lines.get()
    answer = client.post(shop("sale_refund"), {f"r{line.pk}": "1", "key": str(uuid.uuid4())})
    assert answer.status_code == 403
    assert not Refund.objects.exists()


def test_a_blocked_person_is_signed_out_at_once(client, staff):
    client.force_login(staff)
    assert client.get("/").status_code == 200
    User.objects.filter(pk=staff.pk).update(is_active=False)
    assert client.get("/").status_code == 302


def test_a_demoted_owner_loses_access_at_once(client, owner):
    client.force_login(owner)
    assert client.get("/people").status_code == 200
    User.objects.filter(pk=owner.pk).update(role=User.Role.STAFF)
    assert client.get("/people").status_code == 403


def test_new_people_are_staff_unless_someone_says_otherwise():
    assert User(username="new").role == User.Role.STAFF


def test_forms_need_the_csrf_token(owner, shop):
    from django.test import Client

    strict = Client(enforce_csrf_checks=True)
    strict.force_login(owner)
    assert strict.post(shop("sell_checkout"), "{}", content_type="application/json").status_code == 403
    assert strict.post(shop("order_receive")).status_code == 403
