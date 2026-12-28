from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError

from .csvio import MAX_BYTES, MAX_NUMBER
from .models import Category, Product


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            "name",
            "sku",
            "barcode",
            "category",
            "supplier",
            "price",
            "tax_rate",
            "reorder_level",
            "target_stock",
            "is_active",
        ]


class NewProductForm(ProductForm):
    opening_stock = forms.IntegerField(
        min_value=0, max_value=MAX_NUMBER, initial=0, help_text="How many are in the shop right now."
    )
    opening_cost = forms.DecimalField(
        label="cost of each",
        min_value=0,
        max_digits=10,
        decimal_places=2,
        initial=Decimal("0.00"),
        help_text="What you paid for one. Used to work out profit.",
    )


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ["name"]


class ImportForm(forms.Form):
    file = forms.FileField(label="CSV file", widget=forms.FileInput(attrs={"accept": ".csv,text/csv"}))

    def clean_file(self):
        file = self.cleaned_data["file"]
        if file.size > MAX_BYTES:
            raise ValidationError("That file is bigger than 1 MB. Split it into smaller files.")
        return file
