from urllib.parse import urlencode

from django import template
from django.contrib.humanize.templatetags.humanize import intcomma

from catalog.money import round_money

register = template.Library()


@register.simple_tag(takes_context=True)
def money(context, value):
    if value is None:
        return "–"
    symbol = context["shop"].currency
    amount = round_money(value)
    gap = " " if symbol[-1:].isalpha() else ""
    sign = "-" if amount < 0 else ""
    return f"{sign}{symbol}{gap}{intcomma(abs(amount))}"


@register.simple_tag(takes_context=True)
def query(context, **changes):
    """The current query string with some values changed, for paging and export links."""
    values = {key: value for key, value in context["request"].GET.items() if key != "page"}
    values.update(changes)
    return "?" + urlencode({key: value for key, value in values.items() if value not in ("", None)})


@register.filter
def signed(value):
    return f"+{value}" if value > 0 else str(value)
