import json
import uuid
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from accounts.models import ShopSettings
from accounts.permissions import owner_required
from catalog.models import Category, Product
from inventory.services import StockError
from reports.periods import Period

from .models import Payment, Sale
from .services import MAX_LINES, SaleError, checkout, refund

SEARCH_LIMIT = 40


@require_GET
def sell(request):
    shop = ShopSettings.load()
    limit = Decimal(100) if request.user.is_owner else shop.staff_discount_limit
    return render(
        request,
        "sales/sell.html",
        {
            "categories": Category.objects.filter(products__is_active=True).distinct(),
            "payments": Payment.choices,
            "discount_limit": limit,
        },
    )


@require_GET
def sell_search(request):
    """Products for the sell screen. Costs are left out, because staff can read this."""
    text = request.GET.get("q", "").replace("\x00", "").strip()
    products = Product.objects.filter(is_active=True)
    shop = ShopSettings.load()
    exact = products.filter(barcode=text).first() if text else None
    exact = exact or (products.filter(sku__iexact=text).first() if text else None)
    category = request.GET.get("category", "")
    if category.isdecimal():
        products = products.filter(category_id=category)
    # Things you can sell come first.
    rows = sorted(products.search(text)[:SEARCH_LIMIT], key=lambda product: product.on_hand == 0)

    def card(product):
        return {
            "id": product.pk,
            "name": product.name,
            "sku": product.sku,
            "price": str(product.price),
            "tax": str(product.tax_rate_in(shop)),
            "stock": product.on_hand,
            "low": product.is_low,
        }

    return JsonResponse({"products": [card(row) for row in rows], "exact": card(exact) if exact else None})


def _decimal(value, label):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        number = None
    if number is None or not number.is_finite() or abs(number) > 10**9 or number.as_tuple().exponent < -2:
        raise SaleError(f"The {label} isn't a valid number.")
    return number


def _read_basket(request):
    """Turn the posted JSON into arguments for checkout(), trusting none of it."""
    try:
        data = json.loads(request.body)
        key = uuid.UUID(str(data["key"]))
        items = [(item["id"], item["quantity"]) for item in data["items"]]
        payment = str(data["payment"])
    except (ValueError, KeyError, TypeError) as error:
        raise SaleError("That basket couldn't be read. Reload the page and try again.") from error
    if len(items) > MAX_LINES or any(type(part) is not int or abs(part) > 2**31 for item in items for part in item):
        raise SaleError("That basket couldn't be read. Reload the page and try again.")
    cash = data.get("cash")
    return {
        "key": key,
        "items": items,
        "payment": payment,
        "discount_percent": _decimal(data.get("discount") or 0, "discount"),
        "cash_received": None if cash in (None, "") else _decimal(cash, "cash received"),
        "expected_total": _decimal(data.get("total"), "total"),
    }


@require_POST
def sell_checkout(request):
    try:
        sale = checkout(user=request.user, **_read_basket(request))
    except (SaleError, StockError) as error:
        return JsonResponse({"error": str(error)}, status=409)
    return JsonResponse(
        {
            "number": sale.number,
            "total": str(sale.total),
            "change": None if sale.change_due is None else str(sale.change_due),
            "receipt": reverse("sale", args=[sale.pk]),
        }
    )


def sale_list(request):
    period = Period.from_request(request, default_days=7)
    rows = Sale.objects.filter(created_at__gte=period.start, created_at__lt=period.end).select_related("cashier")
    if not request.user.is_owner:
        rows = rows.filter(cashier=request.user)
    number = request.GET.get("q", "").upper().removeprefix("S-").lstrip("0")
    if number.isdecimal() and len(number) < 12:
        rows = Sale.objects.select_related("cashier").filter(pk=number)
        if not request.user.is_owner:
            rows = rows.filter(cashier=request.user)
    page = Paginator(rows.prefetch_related("refunds"), 30).get_page(request.GET.get("page"))
    return render(request, "sales/sales.html", {"page": page, "period": period})


def sale_detail(request, pk):
    sale = get_object_or_404(Sale.objects.select_related("cashier"), pk=pk)
    if not request.user.is_owner and sale.cashier_id != request.user.pk:
        raise PermissionDenied
    lines = list(sale.lines.all())
    return render(
        request,
        "sales/sale.html",
        {
            "sale": sale,
            "lines": lines,
            "refunds": sale.refunds.select_related("user").prefetch_related("lines__sale_line"),
            "can_refund": request.user.is_owner and any(line.returnable for line in lines),
            "refund_key": uuid.uuid4(),
        },
    )


@owner_required
@require_POST
def sale_refund(request, pk):
    sale = get_object_or_404(Sale, pk=pk)
    try:
        quantities = {}
        for line in sale.lines.all():
            text = (request.POST.get(f"r{line.pk}") or "0").strip()
            if not text.isdecimal() or len(text) > 7:
                raise SaleError("Write each quantity as a whole number.")
            quantities[line.pk] = int(text)
        try:
            key = uuid.UUID(request.POST.get("key", ""))
        except ValueError as error:
            raise SaleError("That form is out of date. Try again.") from error
        made = refund(
            sale_id=pk,
            quantities=quantities,
            user=request.user,
            restock=request.POST.get("restock") == "yes",
            reason=request.POST.get("reason", "").strip()[:200],
            key=key,
        )
    except (SaleError, StockError) as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Refunded {made.total}.")
    return redirect("sale", pk=pk)
