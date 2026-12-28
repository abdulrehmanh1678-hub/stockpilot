# StockPilot

[![CI](https://github.com/abdulrehmanh1678-hub/stockpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/abdulrehmanh1678-hub/stockpilot/actions/workflows/ci.yml)

**Stock, purchasing and a till for small shops, with numbers you can trust.**

Many small shops track stock in a notebook or a spreadsheet. It goes wrong the first time two people sell
the last item, or someone saves an old copy over a new one. StockPilot is one web app for the counter and
the back office, built so that can't happen.

![Today: takings, profit and a chart of the last 14 days](docs/today.png)

| Sell screen | What to reorder |
|---|---|
| ![The sell screen with a basket](docs/sell.png) | ![Reorder suggestions grouped by supplier](docs/reorder.png) |
| **Sales report** | **A product's full history** |
| ![The sales report](docs/report.png) | ![A product and every change to its stock](docs/product.png) |

<p>
  <img src="docs/phone-sell.png" width="250" alt="The sell screen on a phone">
  <img src="docs/phone-today.png" width="250" alt="Today on a phone">
</p>

## What it does

- **Sell:** search, tap or scan a barcode. Discounts, cash with change, card or transfer, and a receipt to print.
- **Stock:** every change is written to a history that can't be edited, with who, when and why.
- **Counts:** type what is on the shelf. If something sold while you were counting, you are asked to check again.
- **Low-stock alerts:** a level for each product, and a reorder list that knows what is already on its way.
- **Suppliers and orders:** draft an order from the suggestions, then book in deliveries, in parts if need be,
  and close an order when the rest isn't coming.
- **Refunds:** part or all of a sale, with the goods put back in stock or written off.
- **Tax:** one rate for the shop, and another for any product that needs it. The receipt and the reports list each rate.
- **Reports:** revenue, tax, cost and profit by day, product, category, person, tax rate or payment type. Stock value, and
  products that haven't sold in 60 days.
- **CSV:** import products with a preview that lists every mistake by row. Export products, sales, stock and history.
- **Two roles:** owners see everything. Staff sell and book in deliveries, and never see costs or profit.

## Try it

You need Python 3.12 or newer. This uses SQLite, so there is no database to set up.

```bash
git clone https://github.com/abdulrehmanh1678-hub/stockpilot
cd stockpilot
python -m venv .venv
source .venv/bin/activate        # on Windows: .venv\Scripts\activate
pip install -r requirements.txt
export DEBUG=1                   # on Windows PowerShell: $env:DEBUG = "1"
python manage.py migrate
python manage.py seed_demo --password demo-pass-1234
python manage.py runserver
```

Open <http://localhost:8000> and sign in as `owner` or `staff` with the password you chose. The demo is a
made-up corner shop with 36 products and seven weeks of sales.

## Run it for a real shop

```bash
cp .env.example .env             # then fill in SECRET_KEY and POSTGRES_PASSWORD
docker compose up --build -d
docker compose exec app python manage.py create_owner yourname
```

This starts the app and PostgreSQL. To put it on the internet, place it behind a proxy that handles HTTPS, set
`HTTPS=1`, `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`, and make sure the proxy sets `X-Forwarded-Proto` itself.
Back up the `db` volume: `docker compose exec db pg_dump -U stockpilot stockpilot > backup.sql`.

## How stock stays right

All stock changes go through one function, [`post_movements`](inventory/services.py). It locks the products,
reads the stock **after** it has the lock, checks the whole basket, and saves the new figure and the history line
together or not at all.

| What could go wrong | What stops it |
|---|---|
| Two tills sell the last item | The second waits for the first, sees 0 left and is refused |
| Two baskets hold the same products in a different order | Locks are always taken in the same order, so neither gets stuck |
| A product goes on a purchase order while it is being sold | The lock covers the stock figure and not links to the product, so neither waits |
| Someone double-clicks Finish, or the connection drops and they retry | Each basket has its own key, and one key makes one sale |
| A product is edited while it is being sold | Saving a product never writes its stock figure |
| A delivery form is sent twice | The form says how much had arrived when it was opened. If that changed, it is refused |
| A count is saved after a sale it didn't include | The count is refused, with the new figure |
| A bug gets past all of this | The database refuses negative stock, and `python manage.py check_stock` compares every figure with its history |

PostgreSQL uses row locks. SQLite has none, so there a sale takes the write lock when it starts.

The [concurrency tests](tests/test_concurrency.py) use real threads and real connections, on both databases, and
CI repeats them 20 times. Taking the lock out makes them fail, so they do test what they claim to.

Money gets the same care. The server works out every price and total itself and refuses a basket whose total
isn't the one the customer was told. Discounts and tax are shared between the lines so they add up to the cent,
and returning a line one item at a time gives back exactly what was paid.

## How it is built

Django 5.2 LTS with PostgreSQL or SQLite, server-made pages, and about 350 lines of plain JavaScript, mostly for the sell
screen. There is no build step.

| Folder | What is in it |
|---|---|
| `inventory` | The stock history and the only code that changes stock |
| `sales` | Checkout, refunds and the sell screen |
| `purchasing` | Suppliers, orders, deliveries and reorder suggestions |
| `catalog` | Products, categories and CSV files |
| `reports` | The figures and charts |
| `accounts` | People, roles, sign-in and shop settings |

Some choices worth knowing about:

- Every page needs a sign-in unless its view says otherwise. The [permission tests](tests/test_permissions.py) list
  every address with who may open it, and fail when a new page isn't on the list.
- Django's admin is left out, because it would let someone change a stock figure without a history line.
- A strict content security policy blocks all inline scripts and styles.
- Eight wrong passwords for one name block it for ten minutes. A browser that has signed in with that name before has
  a count of its own, so a stranger who guesses at a name can't lock its owner out of the shop's own till.

## Tests

```bash
pip install -r requirements-dev.txt
DEBUG=1 pytest
```

There are 271 tests. CI runs them on Python 3.12 and 3.13 with SQLite and PostgreSQL, then starts the Docker
setup and [uses the shop in a real browser](scripts/browser_check.py), with two tills after the same stock.

## What it doesn't do

- Quantities are whole numbers, so it can't sell by weight.
- Card payments are only noted down. The card machine stays separate.
- It is made for one shop in one place.
- Each product has one tax rate. It can't add two taxes on one line, such as a state and a city tax.

## License

[MIT](LICENSE)
