"""Reading and writing the product spreadsheet."""

import codecs
import csv
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.http import HttpResponse

from inventory.models import StockMovement
from inventory.services import Change, post_movements
from purchasing.models import Supplier

from .models import Category, Product

COLUMNS = [
    "sku",
    "name",
    "category",
    "supplier",
    "barcode",
    "price",
    "tax_rate",
    "low_stock_level",
    "target_stock",
    "for_sale",
    "stock",
    "cost",
]
MAX_ROWS = 5000
MAX_BYTES = 1024 * 1024
MAX_NUMBER = 1_000_000
YES, NO = {"yes", "y", "true", "1"}, {"no", "n", "false", "0"}
NUMBER = re.compile(r"\d+(\.\d+)?|\d{1,3}(,\d{3})+(\.\d+)?")
RISKY_START = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value):
    """Stop a spreadsheet from running a cell that starts like a formula."""
    if isinstance(value, str) and value.startswith(RISKY_START):
        return "'" + value
    return value


def _unsafe_cell(value):
    """Undo safe_cell, so an exported file imports back unchanged."""
    return value[1:] if value.startswith("'") and value[1:].startswith(RISKY_START) else value


def csv_response(filename, header, rows):
    response = HttpResponse("\ufeff", content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow(header)
    for row in rows:
        writer.writerow([safe_cell(cell) for cell in row])
    return response


def export_products():
    products = Product.objects.select_related("category", "supplier").order_by("sku")
    return csv_response(
        "products.csv",
        COLUMNS,
        (
            [
                product.sku,
                product.name,
                product.category.name if product.category else "",
                product.supplier.name if product.supplier else "",
                product.barcode,
                product.price,
                "" if product.tax_rate is None else product.tax_rate,
                product.reorder_level,
                product.target_stock,
                "yes" if product.is_active else "no",
                product.on_hand,
                product.average_cost,
            ]
            for product in products
        ),
    )


@dataclass
class Row:
    number: int
    product: Product
    is_new: bool
    category: str | None
    supplier: str | None
    stock: int
    cost: Decimal
    changes: list = field(default_factory=list)


@dataclass
class Plan:
    """What an import would do. Nothing is saved until apply() runs."""

    rows: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    stock_ignored: int = 0

    @property
    def new(self):
        return [row for row in self.rows if row.is_new]

    @property
    def changed(self):
        return [row for row in self.rows if not row.is_new and row.changes]

    @property
    def unchanged(self):
        return len(self.rows) - len(self.new) - len(self.changed)


def decode(data):
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")  # Excel's "Unicode text"
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")  # older versions of Excel


def _read(text):
    first = text.lstrip().split("\n", 1)[0]
    delimiter = max(",;\t", key=first.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    header = [cell.strip().lower().replace(" ", "_").replace("-", "_") for cell in next(reader, [])]
    return header, reader


def _number(text, label, *, whole=False, places=2):
    if not NUMBER.fullmatch(text):
        raise ValueError(f'"{text}" is not a {label}. Write only the number, such as 12 or 12.50.')
    value = Decimal(text.replace(",", ""))
    if value > MAX_NUMBER:
        raise ValueError(f"the {label} is too big.")
    if whole:
        if value != int(value):
            raise ValueError(f"the {label} must be a whole number.")
        return int(value)
    return value.quantize(Decimal(1).scaleb(-places))


def plan_import(text):
    """Check a whole file and list every problem at once, with its row number."""
    plan = Plan()
    try:
        header, reader = _read(text)
        records = [(reader.line_num, cells) for cells in reader if any(cell.strip() for cell in cells)]
    except csv.Error as error:
        plan.errors.append(f"This file can't be read as a CSV: {error}.")
        return plan
    if "sku" not in header:
        plan.errors.append('The first row needs column names, and one of them has to be "sku".')
        return plan
    unknown = [name for name in header if name and name not in COLUMNS]
    if unknown:
        plan.errors.append(f"Unknown columns: {', '.join(unknown)}. The columns are {', '.join(COLUMNS)}.")
    if len(set(header)) != len(header):
        plan.errors.append("Two columns have the same name.")
    if len(records) > MAX_ROWS:
        plan.errors.append(f"There are {len(records)} rows. Import up to {MAX_ROWS} at a time.")
    if not records:
        plan.errors.append("There are no products in this file.")
    if plan.errors:
        return plan

    existing = {product.sku.lower(): product for product in Product.objects.select_related("category", "supplier")}
    barcode_owner = {product.barcode: sku for sku, product in existing.items() if product.barcode}
    seen = {}
    for number, cells in records:
        cell = {name: _unsafe_cell(value.strip()) for name, value in zip(header, cells, strict=False) if name}
        try:
            row = _plan_row(number, cell, existing, seen, barcode_owner)
        except ValueError as error:
            plan.errors.append(f"Row {number}: {error}")
            continue
        if not row.is_new and (cell.get("stock") or cell.get("cost")):
            plan.stock_ignored += 1
        plan.rows.append(row)
    return plan


def _plan_row(number, cell, existing, seen, barcode_owner):
    sku = cell.get("sku", "")
    if not sku:
        raise ValueError("the SKU is missing.")
    key = sku.lower()
    if key in seen:
        raise ValueError(f"SKU {sku} is already on row {seen[key]}.")
    seen[key] = number
    product = existing.get(key)
    is_new = product is None
    if is_new:
        product = Product(sku=sku)
        for name in ("name", "price"):
            if not cell.get(name):
                raise ValueError(f"a new product needs a {name}.")

    for name, value in cell.items():
        if "\x00" in value:
            raise ValueError(f"the {name} has a character in it that can't be stored.")

    updates = {}
    if cell.get("name"):
        updates["name"] = cell["name"]
    if cell.get("price"):
        updates["price"] = _number(cell["price"], "price")
    if rate := cell.get("tax_rate"):
        # An empty cell leaves things as they are, so going back to the shop's rate needs a word.
        updates["tax_rate"] = None if rate.lower() == "shop" else _number(rate.removesuffix("%").strip(), "tax rate")
        if updates["tax_rate"] is not None and updates["tax_rate"] > 100:
            raise ValueError("the tax rate is more than 100.")
    if cell.get("low_stock_level"):
        updates["reorder_level"] = _number(cell["low_stock_level"], "low-stock level", whole=True)
    if cell.get("target_stock"):
        updates["target_stock"] = _number(cell["target_stock"], "target stock", whole=True)
    if answer := cell.get("for_sale", "").lower():
        if answer not in YES | NO:
            raise ValueError('for_sale must be "yes" or "no".')
        updates["is_active"] = answer in YES
    if barcode := cell.get("barcode"):
        if barcode_owner.get(barcode, key) != key:
            raise ValueError(f"barcode {barcode} belongs to another product.")
        barcode_owner[barcode] = key
        updates["barcode"] = barcode
    for name, limit in (("sku", 40), ("name", 120), ("barcode", 40), ("category", 60), ("supplier", 100)):
        if len(cell.get(name, "")) > limit:
            raise ValueError(f"the {name} is longer than {limit} characters.")

    changes = []
    for name, value in updates.items():
        if getattr(product, name) != value:
            changes.append(name)
            setattr(product, name, value)
    for name in ("category", "supplier"):
        current = getattr(product, name)
        if cell.get(name) and (current is None or current.name.lower() != cell[name].lower()):
            changes.append(name)
    stock = _number(cell["stock"], "stock figure", whole=True) if cell.get("stock") else 0
    cost = _number(cell["cost"], "cost", places=4) if cell.get("cost") else Decimal(0)
    return Row(
        number=number,
        product=product,
        is_new=is_new,
        category=cell.get("category") or None,
        supplier=cell.get("supplier") or None,
        stock=stock if is_new else 0,
        cost=cost,
        changes=changes,
    )


def _finder(model):
    """Look a name up whatever its capitals, and create it the first time it is needed."""
    known = {item.name.lower(): item for item in model.objects.all()}

    def find(name):
        if name.lower() not in known:
            known[name.lower()] = model.objects.create(name=name)
        return known[name.lower()]

    return find


@transaction.atomic
def apply(plan, user):
    if plan.errors:
        raise ValueError("Fix the errors before importing.")
    category, supplier = _finder(Category), _finder(Supplier)
    opening = []
    for row in plan.rows:
        if row.category:
            row.product.category = category(row.category)
        if row.supplier:
            row.product.supplier = supplier(row.supplier)
        if row.is_new or row.changes:
            row.product.save()
        if row.stock:
            opening.append(Change(row.product.pk, row.stock, row.cost))
    if opening:
        post_movements(opening, kind=StockMovement.Kind.OPENING, user=user, note="CSV import")
