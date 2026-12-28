import csv
import io
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from catalog import csvio
from catalog.models import Category, Product
from purchasing.models import Supplier

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("stock_adds_up")]


def run(text, user):
    plan = csvio.plan_import(text)
    assert not plan.errors, plan.errors
    csvio.apply(plan, user)
    return plan


def test_new_products_arrive_with_stock_and_cost(owner):
    run(
        "SKU,Name,Category,Supplier,Price,Stock,Cost,Low stock level\n"
        'T-1,"Tea, green",Drinks,Acme,"1,200.50",12,800,3\n'
        "T-2,Black tea,drinks,ACME,3,,,\n",
        owner,
    )
    tea = Product.objects.get(sku="T-1")
    assert (tea.name, tea.price, tea.on_hand, tea.average_cost) == ("Tea, green", Decimal("1200.50"), 12, 800)
    assert tea.reorder_level == 3
    assert Category.objects.count() == Supplier.objects.count() == 1  # capitals don't make a second one


def test_known_products_are_updated_but_keep_their_stock(owner, make_product):
    product = make_product(name="Tea", stock=9, price="2.00")
    plan = run(f"sku,price,stock\n{product.sku.lower()},2.50,500\n", owner)
    product.refresh_from_db()
    assert (product.name, product.price, product.on_hand) == ("Tea", Decimal("2.50"), 9)
    assert (len(plan.new), len(plan.changed), plan.stock_ignored) == (0, 1, 1)


def test_a_character_the_database_cannot_store_is_refused(as_owner):
    # PostgreSQL has no NUL in text. This used to pass the check and then fail while saving.
    file = SimpleUploadedFile("products.csv", b"sku,name,price\nA,Tea,1\nB,Bad\x00name,2\n")
    page = as_owner.post("/products/import", {"file": file}).content.decode()
    assert "Row 3: the name has a character in it that can&#x27;t be stored." in page
    assert as_owner.post("/products/import/confirm", follow=True).status_code == 200
    assert not Product.objects.exists()


@pytest.mark.parametrize("encoding", ["utf-16", "utf-8-sig", "cp1252"])
@pytest.mark.parametrize("mark", [",", ";", "\t"])
def test_files_as_spreadsheets_save_them(owner, encoding, mark):
    text = "SKU,Name,Price\r\nA,Crème brûlée,2.50\r\n".replace(",", mark)
    run(csvio.decode(text.encode(encoding)), owner)
    product = Product.objects.get()
    assert (product.name, product.price) == ("Crème brûlée", Decimal("2.50"))


def test_every_mistake_is_listed_at_once(make_product):
    make_product(barcode="111")
    plan = csvio.plan_import(
        "sku,name,price,barcode,stock,for_sale\n"
        ",No sku,1,,,\n"
        "A,,1,,,\n"
        "B,Bee,Rs 5,,,\n"
        "C,Cee,1,111,,\n"
        "D,Dee,1,,2.5,\n"
        "E,Ee,1,,,maybe\n"
        "F,Eff,-1,,,\n"
        "G,Gee,1,,,\n"
        "g,Gee again,1,,,\n"
        "H,Aitch,NaN,,,\n"
    )
    assert plan.errors == [
        "Row 2: the SKU is missing.",
        "Row 3: a new product needs a name.",
        'Row 4: "Rs 5" is not a price. Write only the number, such as 12 or 12.50.',
        "Row 5: barcode 111 belongs to another product.",
        "Row 6: the stock figure must be a whole number.",
        'Row 7: for_sale must be "yes" or "no".',
        'Row 8: "-1" is not a price. Write only the number, such as 12 or 12.50.',
        "Row 10: SKU g is already on row 9.",
        'Row 11: "NaN" is not a price. Write only the number, such as 12 or 12.50.',
    ]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "column names"),
        ("name,price\nTea,1\n", "column names"),
        ("sku,colour\nA,red\n", "Unknown columns: colour"),
        ("sku,name,name\nA,b,c\n", "same name"),
        ("sku,name\n\n", "no products"),
        ("sku\n" + "A\n" * 5001, "5001 rows"),
    ],
)
def test_files_that_make_no_sense(text, message):
    assert message in csvio.plan_import(text).errors[0]


def test_export_imports_back_without_changes(as_owner, owner, make_product):
    make_product(name="=SUM(A1)", stock=5, category=Category.objects.create(name="@odd"))
    make_product(name="Plain", price="3.10")
    answer = as_owner.get("/products/export.csv")
    text = csvio.decode(answer.content)
    names = [row["name"] for row in csv.DictReader(io.StringIO(text))]
    assert names == ["'=SUM(A1)", "Plain"]  # a spreadsheet will show it, not run it
    plan = run(text, owner)
    assert (plan.new, plan.changed, plan.unchanged) == ([], [], 2)


def test_tax_rates(as_owner, owner, make_product):
    make_product(name="Mug", tax_rate=Decimal("7.25"))
    make_product(name="Book")
    run("sku,name,price,tax_rate\nA,Egg,1,0\nB,Lamp,1,\nC,Milk,1,5 %\nT-001,,,SHOP\nT-002,,,19.6\n", owner)
    rates = dict(Product.objects.values_list("name", "tax_rate"))
    assert rates == {"Egg": 0, "Lamp": None, "Milk": 5, "Mug": None, "Book": Decimal("19.6")}
    text = csvio.decode(as_owner.get("/products/export.csv").content)
    assert [row["tax_rate"] for row in csv.DictReader(io.StringIO(text))] == ["0.00", "", "5.00", "", "19.60"]
    assert run(text, owner).unchanged == 5
    assert csvio.plan_import("sku,tax_rate\nA,101\nB,high\n").errors == [
        "Row 2: the tax rate is more than 100.",
        'Row 3: "high" is not a tax rate. Write only the number, such as 12 or 12.50.',
    ]


def test_semicolons_and_old_excel_files(owner):
    run(csvio.decode("sku;name;price\nA;Café;2\n".encode("cp1252")), owner)
    assert Product.objects.get().name == "Café"


def upload(client, text):
    return client.post("/products/import", {"file": SimpleUploadedFile("products.csv", text.encode())})


def test_import_pages(as_owner):
    page = upload(as_owner, "sku,name,price,stock\nA,Tea,2,5\n")
    assert b"1 new, 0 updated" in page.content
    assert not Product.objects.exists()  # nothing is saved before the second step
    page = as_owner.post("/products/import/confirm", follow=True)
    assert b"1 added" in page.content
    assert Product.objects.get().on_hand == 5
    page = as_owner.post("/products/import/confirm", follow=True)
    assert b"Choose the file again" in page.content
    page = upload(as_owner, "sku,name,price\nB,,2\n")
    assert b"a new product needs a name" in page.content


def test_products_changed_between_preview_and_import(as_owner, make_product):
    upload(as_owner, "sku,name,price,barcode\nA,Tea,2,555\n")
    make_product(barcode="555")
    page = as_owner.post("/products/import/confirm")
    assert b"belongs to another product" in page.content
    assert not Product.objects.filter(sku="A").exists()


def test_big_files_are_refused(as_owner):
    assert b"bigger than 1 MB" in upload(as_owner, "sku\n" + "x" * csvio.MAX_BYTES).content
