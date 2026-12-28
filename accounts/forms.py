from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError

from .devices import known_device
from .models import LoginFailure, ShopSettings, User


class SignInForm(AuthenticationForm):
    def clean(self):
        username = self.cleaned_data.get("username") or ""
        device = known_device(self.request, username)
        if LoginFailure.is_blocked(username, device):
            raise ValidationError("Too many wrong passwords. Wait a few minutes, then try again.")
        try:
            cleaned = super().clean()
        except ValidationError:
            LoginFailure.record(username, device)
            raise
        LoginFailure.clear(username, device)
        return cleaned


class PersonForm(forms.ModelForm):
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}), required=False, strip=False
    )

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "role", "is_active"]
        help_texts = {"username": "", "is_active": "Untick to stop this person signing in."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        adding = self.instance.pk is None
        self.fields["password"].required = adding
        self.fields["password"].help_text = (
            "At least 10 characters." if adding else "Leave empty to keep the current password."
        )

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("password")
        if password:
            try:
                password_validation.validate_password(password, self.instance)
            except ValidationError as error:
                self.add_error("password", error)
        keeps_owner = cleaned.get("role") == User.Role.OWNER and cleaned.get("is_active")
        if self.instance.pk and not keeps_owner:
            others = User.objects.filter(role=User.Role.OWNER, is_active=True).exclude(pk=self.instance.pk)
            was_owner = User.objects.filter(pk=self.instance.pk, role=User.Role.OWNER, is_active=True)
            if was_owner.exists() and not others.exists():
                raise ValidationError("This is the only owner. Make someone else an owner first.")
        return cleaned

    def save(self, commit=True):
        if self.cleaned_data.get("password"):
            self.instance.set_password(self.cleaned_data["password"])
        return super().save(commit)


class ShopForm(forms.ModelForm):
    class Meta:
        model = ShopSettings
        fields = [
            "name",
            "address",
            "currency",
            "tax_rate",
            "prices_include_tax",
            "staff_discount_limit",
            "receipt_note",
        ]
