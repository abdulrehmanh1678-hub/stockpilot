from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

percent = [MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))]


class User(AbstractUser):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        STAFF = "staff", "Staff"

    # The safe role is the default, so a forgotten field never creates an owner.
    role = models.CharField(max_length=10, choices=Role, default=Role.STAFF)

    @property
    def is_owner(self):
        return self.is_active and self.role == self.Role.OWNER

    @property
    def display_name(self):
        return self.get_full_name() or self.username


class ShopSettings(models.Model):
    """One row holding the shop's own details."""

    name = models.CharField(max_length=80, default="My shop")
    address = models.CharField(max_length=200, blank=True)
    currency = models.CharField("currency symbol", max_length=5, default="$")
    tax_rate = models.DecimalField(
        "tax rate (%)", max_digits=5, decimal_places=2, default=Decimal("0"), validators=percent
    )
    prices_include_tax = models.BooleanField(
        default=False, help_text="Tick this if the prices on your shelves already include tax."
    )
    staff_discount_limit = models.DecimalField(
        "largest discount staff may give (%)",
        max_digits=5,
        decimal_places=2,
        default=Decimal("10"),
        validators=percent,
        help_text="Owners can give any discount.",
    )
    receipt_note = models.CharField(max_length=200, blank=True, default="Thank you for your visit.")

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first() or cls(pk=1)


class LoginFailure(models.Model):
    """Recent failed sign-ins. Kept in the database so every web worker sees the same count."""

    username = models.CharField(max_length=150, db_index=True)
    # Set when the browser had signed in with this name before. Such a browser has a count of
    # its own, so a stranger who knows a name can't lock its owner out of the shop's own till.
    device = models.CharField(max_length=32, blank=True)
    at = models.DateTimeField(default=timezone.now)

    @classmethod
    def _window_start(cls):
        return timezone.now() - timedelta(minutes=settings.LOGIN_FAILURE_WINDOW_MINUTES)

    @classmethod
    def is_blocked(cls, username, device=""):
        recent = cls.objects.filter(username=username.lower()[:150], device=device, at__gte=cls._window_start())
        return recent.count() >= settings.LOGIN_MAX_FAILURES

    @classmethod
    def record(cls, username, device=""):
        cls.objects.filter(at__lt=cls._window_start()).delete()
        cls.objects.create(username=username.lower()[:150], device=device)

    @classmethod
    def clear(cls, username, device=""):
        cls.objects.filter(username=username.lower()[:150], device=device).delete()
