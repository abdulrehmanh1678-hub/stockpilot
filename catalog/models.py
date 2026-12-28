from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone


class Category(models.Model):
    name = models.CharField(max_length=60)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "categories"
        constraints = [
            models.UniqueConstraint(
                Lower("name"), name="category_name_unique", violation_error_message="That category already exists."
            )
        ]

    def __str__(self):
        return self.name


class ProductQuerySet(models.QuerySet):
    def low(self):
        return self.filter(is_active=True, reorder_level__gt=0, on_hand__lte=F("reorder_level"))

    def search(self, text):
        for word in text.replace("\x00", "").split():
            self = self.filter(Q(name__icontains=word) | Q(sku__icontains=word) | Q(barcode__icontains=word))
        return self


class Product(models.Model):
    # Changed only by inventory.services, through UPDATE statements made while the row is locked.
    STOCK_FIELDS = frozenset({"on_hand", "average_cost"})

    sku = models.CharField("SKU", max_length=40)
    name = models.CharField(max_length=120)
    barcode = models.CharField(max_length=40, blank=True, db_index=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, null=True, blank=True, related_name="products")
    supplier = models.ForeignKey(
        "purchasing.Supplier", on_delete=models.PROTECT, null=True, blank=True, related_name="products"
    )
    price = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    tax_rate = models.DecimalField(
        "tax rate (%)",
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
        help_text="Leave empty for the shop's usual rate. Write 0 for something without tax.",
    )
    reorder_level = models.PositiveIntegerField(
        "low-stock level", default=0, help_text="You get an alert at this number or below. 0 turns the alert off."
    )
    target_stock = models.PositiveIntegerField(
        default=0, help_text="How many you like to have. Reorder suggestions fill up to this number."
    )
    is_active = models.BooleanField("for sale", default=True)
    on_hand = models.IntegerField(default=0, editable=False)
    average_cost = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal("0"), editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    objects = ProductQuerySet.as_manager()

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(
                Lower("sku"), name="product_sku_unique", violation_error_message="Another product has this SKU."
            ),
            models.UniqueConstraint(
                fields=["barcode"],
                condition=~Q(barcode=""),
                name="product_barcode_unique",
                violation_error_message="Another product has this barcode.",
            ),
            # The last line of defence: even code with a bug in it can't oversell.
            models.CheckConstraint(condition=Q(on_hand__gte=0), name="product_stock_not_negative"),
            models.CheckConstraint(condition=Q(price__gte=0), name="product_price_not_negative"),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        """Never write the stock figures from here.

        A plain save() writes every column. If a sale went through while an edit form was
        open, that would put the old stock figure back.
        """
        if self._state.adding:
            if self.on_hand or self.average_cost:
                raise ValueError("New products start at zero. Add stock through inventory.services.")
        else:
            asked = kwargs.get("update_fields")
            if asked is None:
                names = {field.name for field in self._meta.concrete_fields if not field.primary_key}
                kwargs["update_fields"] = names - self.STOCK_FIELDS
            elif self.STOCK_FIELDS & set(asked):
                raise ValueError("Stock changes go through inventory.services.")
        super().save(*args, **kwargs)

    @property
    def is_low(self):
        return self.is_active and self.reorder_level > 0 and self.on_hand <= self.reorder_level

    def tax_rate_in(self, shop):
        return shop.tax_rate if self.tax_rate is None else self.tax_rate

    @property
    def stock_value(self):
        return self.average_cost * self.on_hand
