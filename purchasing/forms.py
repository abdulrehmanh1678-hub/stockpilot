from django import forms

from .models import PurchaseOrder, Supplier


class SupplierForm(forms.ModelForm):
    class Meta:
        model = Supplier
        fields = ["name", "contact", "phone", "email", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 3})}


class OrderForm(forms.ModelForm):
    class Meta:
        model = PurchaseOrder
        fields = ["supplier", "note"]


class LineForm(forms.Form):
    quantity = forms.IntegerField(min_value=0, max_value=100_000)
    cost = forms.DecimalField(min_value=0, max_digits=10, decimal_places=2)
