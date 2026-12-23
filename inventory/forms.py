from django import forms

from .models import StockMovement
from .services import REMOVALS

REASONS = [(kind.value, kind.label) for kind in (*REMOVALS, StockMovement.Kind.FOUND)]


class CountForm(forms.Form):
    counted = forms.IntegerField(label="How many are on the shelf?", min_value=0, max_value=1_000_000)
    seen = forms.IntegerField(widget=forms.HiddenInput)
    note = forms.CharField(max_length=200, required=False)


class AdjustForm(forms.Form):
    kind = forms.ChoiceField(label="What happened?", choices=REASONS)
    quantity = forms.IntegerField(label="How many?", min_value=1, max_value=1_000_000)
    note = forms.CharField(max_length=200, required=False)
