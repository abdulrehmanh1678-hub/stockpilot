from decimal import Decimal
from itertools import count

import pytest

from accounts.models import User
from catalog.models import Product
from inventory.models import StockMovement
from inventory.services import Change, find_mismatches, post_movements

PASSWORD = "a-long-test-password"


@pytest.fixture(autouse=True)
def fast_and_plain(settings, tmp_path):
    settings.STATIC_ROOT = tmp_path
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }


@pytest.fixture
def owner(db):
    return User.objects.create_user("olive", password=PASSWORD, role=User.Role.OWNER)


@pytest.fixture
def staff(db):
    return User.objects.create_user("sam", password=PASSWORD, role=User.Role.STAFF)


@pytest.fixture
def as_owner(client, owner):
    client.force_login(owner)
    return client


@pytest.fixture
def as_staff(client, staff):
    client.force_login(staff)
    return client


@pytest.fixture
def make_product(owner):
    numbers = count(1)

    def make(name=None, stock=0, cost="1.00", price="2.00", **fields):
        number = next(numbers)
        product = Product.objects.create(
            name=name or f"Product {number}", sku=f"T-{number:03d}", price=Decimal(price), **fields
        )
        if stock:
            post_movements([Change(product.pk, stock, Decimal(cost))], kind=StockMovement.Kind.OPENING, user=owner)
            product.refresh_from_db()
        return product

    return make


@pytest.fixture
def stock_adds_up(db):
    """Runs after the test: whatever it did, stock must match the ledger."""
    yield
    assert find_mismatches() == []
