from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class StockMovement(models.Model):
    """One line in the stock ledger. Rows are added and never changed or removed."""

    class Kind(models.TextChoices):
        OPENING = "opening", "Opening stock"
        DELIVERY = "delivery", "Delivery"
        SALE = "sale", "Sale"
        RETURN = "return", "Customer return"
        COUNT = "count", "Stock count"
        DAMAGED = "damaged", "Damaged or expired"
        LOST = "lost", "Lost or stolen"
        OWN_USE = "own_use", "Used in the shop"
        FOUND = "found", "Found"

    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=10, choices=Kind)
    quantity = models.IntegerField()
    balance = models.PositiveIntegerField(help_text="Stock right after this movement.")
    unit_cost = models.DecimalField(max_digits=12, decimal_places=4)
    note = models.CharField(max_length=200, blank=True)
    sale = models.ForeignKey("sales.Sale", on_delete=models.PROTECT, null=True, blank=True, related_name="movements")
    purchase_order = models.ForeignKey(
        "purchasing.PurchaseOrder", on_delete=models.PROTECT, null=True, blank=True, related_name="movements"
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["product", "-id"])]
        constraints = [models.CheckConstraint(condition=~Q(quantity=0), name="movement_not_zero")]

    def __str__(self):
        return f"{self.product_id}: {self.quantity:+d} ({self.kind})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise TypeError("The stock ledger can't be edited. Add a correcting movement instead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("The stock ledger can't be edited. Add a correcting movement instead.")
