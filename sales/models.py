import uuid
from collections import defaultdict

from django.conf import settings
from django.db import models
from django.db.models import F, Q, Sum
from django.utils import timezone


class Payment(models.TextChoices):
    CASH = "cash", "Cash"
    CARD = "card", "Card"
    TRANSFER = "transfer", "Bank transfer"


class Sale(models.Model):
    """A finished sale. Prices, costs and tax are copied in, so later changes don't rewrite history."""

    # Made by the sell screen when a basket starts. Sending one basket twice finds the first sale.
    checkout_key = models.UUIDField(unique=True, default=uuid.uuid4, editable=False)
    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    payment = models.CharField(max_length=10, choices=Payment, default=Payment.CASH)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2)
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        help_text="The shop's own rate that day. Each line has the one it got.",
    )
    tax_included = models.BooleanField(default=False)
    tax = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2)
    cash_received = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.number

    @property
    def number(self):
        return f"S-{self.pk:06d}"

    @property
    def change_due(self):
        return None if self.cash_received is None else self.cash_received - self.total

    @property
    def taxes(self):
        """[(rate, tax)] for the receipt, highest rate first. Lines without tax are left out."""
        by_rate = defaultdict(int)
        for line in self.lines.all():
            by_rate[line.tax_rate] += line.tax
        return sorted(((rate, tax) for rate, tax in by_rate.items() if tax), reverse=True)

    @property
    def refunded(self):
        return self.refunds.aggregate(total=Sum("total"))["total"] or 0


class SaleLine(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT, related_name="sale_lines")
    name = models.CharField(max_length=120)
    sku = models.CharField(max_length=40)
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=4)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    tax = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, help_text="What the customer paid for this line.")
    returned = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="sale_line_quantity_positive"),
            models.CheckConstraint(condition=Q(returned__lte=F("quantity")), name="sale_line_not_over_returned"),
        ]

    @property
    def gross(self):
        return self.unit_price * self.quantity

    @property
    def returnable(self):
        return self.quantity - self.returned


class Refund(models.Model):
    refund_key = models.UUIDField(unique=True, default=uuid.uuid4, editable=False)
    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name="refunds")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    reason = models.CharField(max_length=200, blank=True)
    restocked = models.BooleanField(default=True)
    total = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["-id"]


class RefundLine(models.Model):
    refund = models.ForeignKey(Refund, on_delete=models.CASCADE, related_name="lines")
    sale_line = models.ForeignKey(SaleLine, on_delete=models.PROTECT, related_name="refund_lines")
    quantity = models.PositiveIntegerField()
    tax = models.DecimalField(max_digits=12, decimal_places=2)
    total = models.DecimalField(max_digits=12, decimal_places=2)
