from datetime import UTC, datetime
from decimal import Decimal

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


@pytest.mark.django_db(transaction=True)
def test_old_sales_keep_their_tax_rate():
    """Lines had no rate of their own before. Each one takes the rate of its sale."""

    def migrate(name):
        executor = MigrationExecutor(connection)
        executor.migrate([("sales", name)])
        return MigrationExecutor(connection).loader.project_state([("sales", name)]).apps

    latest = MigrationExecutor(connection).loader.graph.leaf_nodes("sales")[0][1]
    try:
        old = migrate("0001_initial")
        user = old.get_model("accounts", "User").objects.create(username="old")
        product = old.get_model("catalog", "Product").objects.create(sku="A", name="Tea", price=1)
        for rate in ("8.00", "20.00"):
            sale = old.get_model("sales", "Sale").objects.create(
                cashier=user, subtotal=1, total=1, tax_rate=Decimal(rate), created_at=datetime(2026, 1, 1, tzinfo=UTC)
            )
            old.get_model("sales", "SaleLine").objects.create(
                sale=sale, product=product, name="Tea", sku="A", quantity=1, unit_price=1, unit_cost=1, total=1
            )
        new = migrate("0002_saleline_tax_rate")
        lines = new.get_model("sales", "SaleLine").objects.order_by("pk")
        assert [str(line.tax_rate) for line in lines] == ["8.00", "20.00"]
        lines.delete()
        new.get_model("sales", "Sale").objects.all().delete()
    finally:
        migrate(latest)
