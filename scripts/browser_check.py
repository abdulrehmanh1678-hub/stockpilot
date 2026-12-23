"""Use the app the way a shop would, in a real browser, and take the README's pictures.

Needs a running app with the demo data in it:

    pip install playwright && playwright install chromium
    python scripts/browser_check.py http://localhost:8000 --password demo-pass-1234 --shots docs
"""

import argparse
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

parser = argparse.ArgumentParser()
parser.add_argument("address")
parser.add_argument("--password", required=True)
parser.add_argument("--shots", type=Path, default=Path("shots"))
options = parser.parse_args()
options.shots.mkdir(parents=True, exist_ok=True)

problems = []


def open_as(browser, person, **settings):
    context = browser.new_context(base_url=options.address, reduced_motion="reduce", **settings)
    page = context.new_page()
    page.on("pageerror", lambda error: problems.append(f"{person}: {error}"))
    # A 409 is how the app says no to a basket, and the browser logs it. Anything else is a fault.
    page.on(
        "console",
        lambda message: (
            message.type == "error" and "409" not in message.text and problems.append(f"{person}: {message.text}")
        ),
    )
    page.goto("/login")
    page.get_by_label("Username").fill(person)
    page.get_by_label("Password").fill(options.password)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url(options.address.rstrip("/") + "/")
    return page


def shot(page, name, **settings):
    page.screenshot(path=options.shots / f"{name}.png", **settings)


def stock_of(page, text):
    found = page.request.get("/sell/search", params={"q": text}).json()["products"]
    return found[0]["stock"]


def tap(page, name):
    page.locator(".product", has_text=name).first.click()


def check_a_sale(page):
    before = stock_of(page, "Ground coffee")
    page.goto("/sell")
    search = page.get_by_label("Search, or scan a barcode")
    search.fill("coffee")
    expect(page.locator(".product")).to_have_count(1)
    search.press("Enter")
    expect(page.locator("#lines li")).to_have_count(1)
    expect(search).to_have_value("")
    # A scanner types the digits and presses Enter, twice in a row and quickly.
    for _ in range(2):
        search.press_sequentially("200000000024")
        search.press("Enter")
    oats = page.get_by_label("Quantity of Rolled oats, 1 kg")
    expect(oats).to_have_value("2")
    page.get_by_role("button", name="One more Ground coffee").click()
    page.reload()  # the basket survives a reload
    expect(page.get_by_label("Quantity of Ground coffee, 250 g")).to_have_value("2")
    expect(page.locator("#total")).to_have_text("$14.90")
    page.get_by_label("Discount %").fill("10")
    expect(page.locator("#total")).to_have_text("$13.41")
    page.get_by_label("Cash received").fill("20")
    expect(page.locator("#change")).to_have_text("$6.59 change")
    page.locator("#finish").dblclick()
    expect(page.locator("#done-text")).to_contain_text("Give $6.59 change.")
    assert stock_of(page, "Ground coffee") == before - 2, "a double click must sell once"
    page.get_by_role("link", name="Receipt").click()
    expect(page.locator(".receipt")).to_contain_text("$13.41")


def check_two_tills(first, second):
    """Both tills want everything that's left. One gets it, and the other is told."""
    left = stock_of(first, "Jigsaw puzzle")
    for page in (first, second):
        page.goto("/sell")
        page.get_by_label("Search, or scan a barcode").fill("jigsaw")
        expect(page.locator(".product")).to_have_count(1)
        tap(page, "Jigsaw")
        box = page.get_by_label("Quantity of Jigsaw")
        box.fill(str(left))
        box.press("Tab")
        page.get_by_text("Card", exact=True).click()
    first.locator("#finish").click()
    expect(first.locator("#done")).to_be_visible()
    second.locator("#finish").click()
    expect(second.locator("#problem")).to_contain_text(re.compile(r"Not enough stock|Only 0"))
    assert stock_of(first, "Jigsaw puzzle") == 0
    first.get_by_role("button", name="Next customer").click()
    expect(first.locator("#lines li")).to_have_count(0)
    second.get_by_role("button", name="Clear").click()


def check_nothing_sticks_out(page, addresses):
    for address in addresses:
        page.goto(address)
        page.wait_for_load_state("networkidle")
        extra = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        if extra > 0:
            problems.append(f"{address} is {extra}px wider than a phone")


def fill_basket(page):
    page.goto("/sell")
    for name in ("Whole milk", "Dark chocolate", "Ground coffee"):
        page.locator(".product", has_text=name).wait_for()
        tap(page, name)
    page.get_by_role("button", name="One more Whole milk").click()
    page.get_by_label("Cash received").fill("20")
    page.locator("#cash").blur()
    page.evaluate("window.scrollTo(0, 0); document.getElementById('products').scrollTo(0, 0)")


def take_pictures(owner, phone, dark):
    owner.goto("/")
    owner.locator(".day").nth(9).hover()
    shot(owner, "today")
    fill_basket(owner)
    shot(owner, "sell")
    owner.get_by_role("button", name="Clear").click()
    for name, address in (("reorder", "/reorder"), ("report", "/reports/sales"), ("products", "/products")):
        owner.goto(address)
        shot(owner, name)
    owner.goto("/products?q=sourdough")
    owner.locator("table a").first.click()
    shot(owner, "product")
    fill_basket(phone)
    shot(phone, "phone-sell", full_page=True)
    phone.get_by_role("button", name="Clear").click()
    phone.goto("/")
    shot(phone, "phone-today")
    dark.goto("/")
    shot(dark, "today-dark")


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    desk = {"viewport": {"width": 1280, "height": 860}, "device_scale_factor": 1.5}
    owner = open_as(browser, "owner", **desk)
    staff = open_as(browser, "staff", **desk)
    phone = open_as(
        browser, "owner", viewport={"width": 390, "height": 844}, device_scale_factor=2, has_touch=True, is_mobile=True
    )
    dark = open_as(browser, "owner", color_scheme="dark", **desk)
    take_pictures(owner, phone, dark)
    check_a_sale(staff)
    shot(staff, "receipt")
    check_two_tills(owner, staff)
    check_nothing_sticks_out(
        phone,
        [
            "/", "/sell", "/products", "/products/1", "/products/1/stock", "/products/import", "/orders", "/orders/1",
            "/reorder", "/movements", "/reports/sales", "/reports/stock", "/people", "/settings", "/sales", "/sales/1",
        ],
    )  # fmt: skip
    browser.close()

if problems:
    raise SystemExit("\n".join(problems))
print("The browser check passed.")
