"""Fill an empty shop with a made-up store and seven weeks of trading.

Everything goes through the same services the app uses, so the demo's history adds up too.
"""

import random
import secrets
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import ShopSettings, User
from catalog.models import Category, Product
from inventory.models import StockMovement
from inventory.services import Change, StockError, adjust, post_movements
from purchasing.models import PurchaseOrder, Supplier
from purchasing.services import draft_from_suggestions, place, receive
from sales.models import Payment
from sales.services import checkout, refund

DAYS = 49

SUPPLIERS = [
    ("Millbrook Wholesale", "Orla Finch", "555-0101", "orders@millbrook.example"),
    ("Sunday Bakehouse", "Teo Marsh", "555-0114", "hello@sundaybake.example"),
    ("Fernhill Dairy", "Nadia Cole", "555-0127", "sales@fernhill.example"),
    ("Brightside Household", "Sam Okafor", "555-0139", "trade@brightside.example"),
]

# name, category, supplier number, cost, price, low-stock level, target, how often it sells
PRODUCTS = [
    ("Sourdough loaf", "Bakery", 1, "1.90", "3.80", 6, 24, 9),
    ("Seeded rolls, pack of 4", "Bakery", 1, "1.10", "2.40", 5, 18, 6),
    ("Butter croissant", "Bakery", 1, "0.70", "1.75", 8, 30, 10),
    ("Cinnamon bun", "Bakery", 1, "0.85", "2.20", 6, 20, 6),
    ("Whole milk, 1 litre", "Dairy", 2, "0.75", "1.45", 12, 40, 14),
    ("Oat drink, 1 litre", "Dairy", 2, "1.05", "2.10", 8, 24, 7),
    ("Salted butter, 250 g", "Dairy", 2, "1.60", "2.85", 6, 20, 6),
    ("Mature cheddar, 350 g", "Dairy", 2, "2.40", "4.25", 5, 16, 5),
    ("Natural yogurt, 500 g", "Dairy", 2, "0.95", "1.90", 6, 20, 5),
    ("Free-range eggs, box of 6", "Dairy", 2, "1.15", "2.30", 8, 30, 9),
    ("Ground coffee, 250 g", "Drinks", 0, "2.90", "5.50", 6, 20, 6),
    ("Breakfast tea, 80 bags", "Drinks", 0, "1.70", "3.20", 5, 18, 5),
    ("Sparkling water, 500 ml", "Drinks", 0, "0.35", "0.95", 18, 72, 12),
    ("Cloudy apple juice, 1 litre", "Drinks", 0, "1.20", "2.40", 6, 24, 5),
    ("Ginger beer, 330 ml", "Drinks", 0, "0.65", "1.60", 10, 36, 6),
    ("Basmati rice, 1 kg", "Pantry", 0, "1.45", "2.75", 6, 24, 5),
    ("Penne pasta, 500 g", "Pantry", 0, "0.55", "1.20", 10, 36, 7),
    ("Chopped tomatoes, 400 g", "Pantry", 0, "0.40", "0.95", 12, 48, 8),
    ("Chickpeas, 400 g", "Pantry", 0, "0.45", "0.90", 10, 36, 5),
    ("Olive oil, 500 ml", "Pantry", 0, "4.20", "7.40", 4, 14, 3),
    ("Sea salt flakes, 250 g", "Pantry", 0, "1.30", "2.60", 3, 12, 2),
    ("Wildflower honey, 340 g", "Pantry", 0, "3.10", "5.90", 4, 12, 2),
    ("Strawberry jam, 340 g", "Pantry", 0, "1.35", "2.80", 4, 16, 3),
    ("Rolled oats, 1 kg", "Pantry", 0, "0.95", "1.95", 5, 20, 4),
    ("Dark chocolate, 100 g", "Snacks", 0, "1.05", "2.25", 8, 30, 8),
    ("Sea salt crisps, 150 g", "Snacks", 0, "0.90", "1.95", 10, 36, 9),
    ("Roasted almonds, 200 g", "Snacks", 0, "2.10", "3.95", 5, 18, 4),
    ("Fruit and oat bar", "Snacks", 0, "0.45", "1.10", 12, 48, 8),
    ("Washing-up liquid, 500 ml", "Household", 3, "0.80", "1.70", 5, 20, 4),
    ("Kitchen roll, 2 pack", "Household", 3, "1.25", "2.50", 5, 20, 5),
    ("Bin bags, roll of 20", "Household", 3, "1.10", "2.30", 4, 16, 3),
    ("Beeswax candle", "Household", 3, "3.40", "7.50", 2, 8, 1),
    ("AA batteries, 4 pack", "Household", 3, "1.80", "4.20", 4, 16, 3),
    ("Hand soap, 300 ml", "Household", 3, "1.30", "2.75", 4, 16, 3),
    ("Picnic blanket", "Household", 3, "9.50", "19.00", 0, 0, 0),
    ("Jigsaw puzzle, 500 pieces", "Household", 3, "6.20", "12.50", 0, 0, 0),
]


class Command(BaseCommand):
    help = "Fill an empty database with a fictional shop, for trying the app out."

    def add_arguments(self, parser):
        parser.add_argument("--password", help="Password for both demo accounts. A random one is made if left out.")
        parser.add_argument("--seed", type=int, default=7)

    @transaction.atomic
    def handle(self, *args, password, seed, **options):
        if Product.objects.exists() or User.objects.filter(username__in=["owner", "staff"]).exists():
            raise CommandError("This shop already has data in it. The demo only goes into an empty one.")
        self.random = random.Random(seed)
        password = password or secrets.token_urlsafe(9)
        self.make_shop(password)
        self.trade()
        self.stdout.write(self.style.SUCCESS("Demo shop ready. Sign in as owner or as staff."))
        self.stdout.write(f"Password for both: {password}")

    def make_shop(self, password):
        ShopSettings(
            name="Juniper Corner Shop",
            address="12 Example Lane",
            tax_rate=Decimal("8"),
            prices_include_tax=True,
        ).save()
        self.owner = User.objects.create_user("owner", password=password, first_name="Robin", role=User.Role.OWNER)
        self.staff = User.objects.create_user("staff", password=password, first_name="Kit", role=User.Role.STAFF)
        self.suppliers = [
            Supplier.objects.create(name=name, contact=contact, phone=phone, email=email)
            for name, contact, phone, email in SUPPLIERS
        ]
        categories = {name: Category.objects.create(name=name) for name in dict.fromkeys(row[1] for row in PRODUCTS)}
        self.today = timezone.localdate()
        opened = self.moment(self.today - timedelta(days=DAYS + 21), 8)
        self.products, self.weights, self.costs, opening = [], [], {}, []
        for number, (name, category, supplier, cost, price, low, target, weight) in enumerate(PRODUCTS, 1):
            product = Product.objects.create(
                name=name,
                sku=f"{category[:3].upper()}-{number:03d}",
                barcode=f"200000{number:06d}",
                category=categories[category],
                supplier=self.suppliers[supplier],
                price=Decimal(price),
                reorder_level=low,
                target_stock=target * 2,
                created_at=opened,
            )
            self.products.append(product)
            self.weights.append(weight)
            opening.append(Change(product.pk, target * 2 or 5, Decimal(cost)))
            self.costs[product.pk] = Decimal(cost)
        post_movements(opening, kind=StockMovement.Kind.OPENING, user=self.owner, at=opened)

    def moment(self, day, hour, minute=0):
        return timezone.make_aware(datetime.combine(day, time(hour, minute)))

    def trade(self):
        now = timezone.now()
        for ago in range(DAYS, -1, -1):
            day = self.today - timedelta(days=ago)
            busy = 15 if ago % 7 < 3 else 10  # counted back from today, so every demo is alike
            minutes = sorted(self.random.randrange(9 * 60, 19 * 60) for _ in range(busy + self.random.randrange(6)))
            for minute in minutes:
                at = self.moment(day, minute // 60, minute % 60)
                if at < now:
                    self.sell(at)
            # Restock every other day, but not in the last five, so that some things run low.
            if ago % 2 and ago > 5:
                self.restock(day)
            if ago % 11 == 5:
                self.break_something(self.moment(day, 19, 30))
        self.leave_an_order_open()

    def sell(self, at):
        wanted = self.random.choices(self.products, self.weights, k=self.random.choice([1, 1, 2, 2, 3, 3, 4, 5]))
        stock = dict(Product.objects.filter(pk__in=[p.pk for p in wanted]).values_list("pk", "on_hand"))
        items = [(pk, min(self.random.choice([1, 1, 1, 2]), left)) for pk, left in sorted(stock.items()) if left]
        if not items:
            return
        sale = checkout(
            user=self.random.choice([self.owner, self.staff, self.staff]),
            items=items,
            payment=self.random.choice([Payment.CASH, Payment.CARD, Payment.CARD, Payment.TRANSFER]),
            discount_percent=Decimal(self.random.choice([0] * 14 + [5, 10])),
            at=at,
        )
        if self.random.random() < 0.02:
            line = sale.lines.first()
            refund(
                sale_id=sale.pk,
                quantities={line.pk: 1},
                user=self.owner,
                restock=self.random.random() < 0.5,
                reason="Changed their mind",
                at=at + timedelta(minutes=20),
            )

    def restock(self, day):
        for supplier in self.suppliers:
            try:
                order = draft_from_suggestions(supplier, self.owner)
            except StockError:
                continue
            for line in order.lines.all():
                drift = Decimal(self.random.randrange(-4, 7)) / 100
                line.unit_cost = round(self.costs[line.product_id] * (1 + drift), 2)
                line.save(update_fields=["unit_cost"])
            ordered = self.moment(day, 19, 15)
            PurchaseOrder.objects.filter(pk=order.pk).update(created_at=ordered)
            place(order.pk, at=ordered)
            receive(
                order.pk,
                {line.pk: line.quantity for line in order.lines.all()},
                self.staff,
                at=self.moment(day + timedelta(days=1), 8, 10),
            )

    def break_something(self, at):
        product = self.random.choice(Product.objects.filter(on_hand__gt=3))
        adjust(product, kind="damaged", quantity=1, user=self.owner, note="Dropped", at=at)

    def leave_an_order_open(self):
        """Reorder from one supplier, and leave the rest for whoever opens the demo."""
        for supplier in reversed(self.suppliers):
            try:
                place(draft_from_suggestions(supplier, self.owner).pk)
                return
            except StockError:
                continue
