from collections import defaultdict

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import owner_required
from catalog.models import Product
from inventory.services import StockError

from . import services
from .forms import LineForm, OrderForm, SupplierForm
from .models import PurchaseLine, PurchaseOrder, Supplier


@owner_required
def suppliers(request):
    rows = Supplier.objects.annotate(count=Count("products"))
    return render(request, "purchasing/suppliers.html", {"suppliers": rows})


@owner_required
def supplier_edit(request, pk=None):
    supplier = get_object_or_404(Supplier, pk=pk) if pk else None
    form = SupplierForm(request.POST or None, instance=supplier)
    if request.method == "POST" and form.is_valid():
        messages.success(request, f"Saved {form.save().name}.")
        return redirect("suppliers")
    title = "Edit supplier" if supplier else "Add a supplier"
    return render(request, "form.html", {"form": form, "title": title, "back": "suppliers"})


def orders(request):
    rows = PurchaseOrder.objects.select_related("supplier").prefetch_related("lines")
    if not request.user.is_owner:
        rows = rows.filter(status__in=PurchaseOrder.OPEN)  # staff only see what they can receive
    return render(request, "purchasing/orders.html", {"page": Paginator(rows, 25).get_page(request.GET.get("page"))})


@owner_required
def order_new(request):
    form = OrderForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.instance.created_by = request.user
        return redirect("order", pk=form.save().pk)
    return render(request, "form.html", {"form": form, "title": "New purchase order", "back": "orders"})


def order_detail(request, pk):
    order = get_object_or_404(PurchaseOrder.objects.select_related("supplier", "created_by"), pk=pk)
    if not request.user.is_owner and not order.is_open:
        raise PermissionDenied
    lines = list(order.lines.select_related("product"))
    context = {"order": order, "lines": lines, "seen": sum(line.received for line in lines)}
    if order.status == PurchaseOrder.Status.DRAFT:
        used = [line.product_id for line in lines]
        context["products"] = Product.objects.filter(is_active=True).exclude(pk__in=used)
    return render(request, "purchasing/order.html", context)


@owner_required
@require_POST
@transaction.atomic
def order_lines(request, pk):
    """Save every line of a draft in one go. A quantity of 0 takes the line off."""
    order = get_object_or_404(PurchaseOrder.objects.select_for_update(no_key=True), pk=pk)
    if order.status != PurchaseOrder.Status.DRAFT:
        messages.error(request, "Only a draft can be changed.")
        return redirect("order", pk=pk)
    for line in order.lines.select_related("product"):
        form = LineForm({"quantity": request.POST.get(f"q{line.pk}"), "cost": request.POST.get(f"c{line.pk}")})
        if not form.is_valid():
            messages.error(request, f"{line.product.name}: check the quantity and cost.")
        elif form.cleaned_data["quantity"] == 0:
            line.delete()
        else:
            line.quantity, line.unit_cost = form.cleaned_data["quantity"], form.cleaned_data["cost"]
            line.save(update_fields=["quantity", "unit_cost"])
    if request.POST.get("product"):
        _add_line(request, order)
    return redirect("order", pk=pk)


def _add_line(request, order):
    chosen = request.POST["product"]
    product = Product.objects.filter(pk=chosen).first() if chosen.isdecimal() else None
    if product is None or order.lines.filter(product=product).exists():
        messages.error(request, "Choose a product that isn't on this order yet.")
        return
    cost = request.POST.get("cost") or round(services.last_cost(product), 2)
    form = LineForm({"quantity": request.POST.get("quantity"), "cost": cost})
    if form.is_valid() and form.cleaned_data["quantity"]:
        data = form.cleaned_data
        PurchaseLine.objects.create(order=order, product=product, quantity=data["quantity"], unit_cost=data["cost"])
    else:
        messages.error(request, f"{product.name}: check the quantity and cost.")


def _step(request, pk, action, done):
    get_object_or_404(PurchaseOrder, pk=pk)
    try:
        order = action()
    except StockError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, done.format(order=order.number))
    return redirect("order", pk=pk)


@owner_required
@require_POST
def order_place(request, pk):
    return _step(request, pk, lambda: services.place(pk), "{order} is marked as ordered.")


@owner_required
@require_POST
def order_cancel(request, pk):
    return _step(request, pk, lambda: services.cancel(pk), "{order} is cancelled.")


@owner_required
@require_POST
def order_close(request, pk):
    return _step(request, pk, lambda: services.close(pk), "{order} is closed. The rest is no longer on its way.")


@require_POST
def order_receive(request, pk):
    """Staff and owners can both book in a delivery."""
    order = get_object_or_404(PurchaseOrder, pk=pk)
    quantities = {}
    for line in order.lines.all():
        text = (request.POST.get(f"r{line.pk}") or "0").strip()
        if not text.isdecimal() or len(text) > 7:
            messages.error(request, "Write each quantity as a whole number.")
            return redirect("order", pk=pk)
        quantities[line.pk] = int(text)
    seen = request.POST.get("seen", "")
    try:
        order = services.receive(pk, quantities, request.user, seen=int(seen) if seen.isdecimal() else -1)
    except StockError as error:
        messages.error(request, str(error))
        return redirect("order", pk=pk)
    messages.success(request, f"Delivery booked in for {order.number}. Stock is up to date.")
    if request.user.is_owner or order.is_open:
        return redirect("order", pk=pk)
    return redirect("orders")


@owner_required
def reorder(request):
    groups = defaultdict(list)
    for item in services.suggestions():
        groups[item.product.supplier].append(item)
    ordered = sorted(groups.items(), key=lambda pair: (pair[0] is None, pair[0].name if pair[0] else ""))
    return render(
        request,
        "purchasing/reorder.html",
        {"groups": [(supplier, items, any(i.quantity for i in items)) for supplier, items in ordered]},
    )


@owner_required
@require_POST
def reorder_draft(request, pk):
    try:
        order = services.draft_from_suggestions(get_object_or_404(Supplier, pk=pk), request.user)
    except StockError as error:
        messages.error(request, str(error))
        return redirect("reorder")
    messages.success(request, f"{order.number} is ready to check.")
    return redirect("order", pk=order.pk)
