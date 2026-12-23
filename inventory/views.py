from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from accounts.permissions import owner_required
from catalog.csvio import csv_response
from catalog.models import Product
from reports.periods import Period

from . import services
from .forms import AdjustForm, CountForm
from .models import StockMovement


@owner_required
def movements(request):
    period = Period.from_request(request, default_days=30)
    rows = StockMovement.objects.filter(at__gte=period.start, at__lt=period.end).select_related(
        "product", "user", "sale", "purchase_order"
    )
    kind = request.GET.get("kind", "")
    if kind in StockMovement.Kind.values:
        rows = rows.filter(kind=kind)
    if request.GET.get("format") == "csv":
        return csv_response(
            f"stock-movements-{period.slug}.csv",
            ["time", "sku", "product", "what", "change", "stock_after", "unit_cost", "person", "note"],
            (
                [
                    timezone.localtime(row.at).strftime("%Y-%m-%d %H:%M"),
                    row.product.sku,
                    row.product.name,
                    row.get_kind_display(),
                    row.quantity,
                    row.balance,
                    row.unit_cost,
                    row.user.username,
                    row.note,
                ]
                for row in rows.iterator()
            ),
        )
    return render(
        request,
        "inventory/movements.html",
        {
            "page": Paginator(rows, 50).get_page(request.GET.get("page")),
            "period": period,
            "kind": kind,
            "kinds": StockMovement.Kind.choices,
        },
    )


@owner_required
def stock_adjust(request, pk):
    product = get_object_or_404(Product, pk=pk)
    counting = request.POST.get("form") != "adjust"
    posted = request.method == "POST"
    count_form = CountForm(request.POST if posted and counting else None, initial={"seen": product.on_hand})
    adjust_form = AdjustForm(request.POST if posted and not counting else None)
    form = count_form if counting else adjust_form
    if posted and form.is_valid():
        data = form.cleaned_data
        try:
            if counting:
                services.record_count(
                    product, counted=data["counted"], seen=data["seen"], user=request.user, note=data["note"]
                )
            else:
                services.adjust(
                    product, kind=data["kind"], quantity=data["quantity"], user=request.user, note=data["note"]
                )
        except services.StockError as error:
            messages.error(request, str(error))
            return redirect("stock_adjust", pk=pk)
        product.refresh_from_db()
        messages.success(request, f"{product.name}: {product.on_hand} in stock.")
        return redirect("product", pk=pk)
    return render(
        request,
        "inventory/adjust.html",
        {"product": product, "count_form": count_form, "adjust_form": adjust_form},
    )
