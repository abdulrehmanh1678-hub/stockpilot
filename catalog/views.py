from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.permissions import owner_required
from inventory.models import StockMovement
from inventory.services import Change, post_movements

from . import csvio
from .forms import CategoryForm, ImportForm, NewProductForm, ProductForm
from .models import Category, Product

IMPORT_KEY = "product_import"


def product_list(request):
    products = Product.objects.select_related("category", "supplier").search(request.GET.get("q", ""))
    category = request.GET.get("category", "")
    if category.isdecimal():
        products = products.filter(category_id=category)
    show = request.GET.get("show", "")
    if show == "low":
        products = products.low()
    elif show == "out":
        products = products.filter(is_active=True, on_hand=0)
    elif show == "hidden":
        products = products.filter(is_active=False)
    else:
        products = products.filter(is_active=True)
    return render(
        request,
        "catalog/products.html",
        {
            "page": Paginator(products, 25).get_page(request.GET.get("page")),
            "categories": Category.objects.all(),
            "category": category,
            "show": show,
        },
    )


def product_detail(request, pk):
    product = get_object_or_404(Product.objects.select_related("category", "supplier"), pk=pk)
    movements = product.movements.select_related("user", "sale", "purchase_order")
    return render(
        request,
        "catalog/product.html",
        {"product": product, "page": Paginator(movements, 25).get_page(request.GET.get("page"))},
    )


@owner_required
def product_new(request):
    form = NewProductForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            product = form.save()
            if form.cleaned_data["opening_stock"]:
                change = Change(product.pk, form.cleaned_data["opening_stock"], form.cleaned_data["opening_cost"])
                post_movements([change], kind=StockMovement.Kind.OPENING, user=request.user)
        messages.success(request, f"Added {product.name}.")
        return redirect("product", pk=product.pk)
    return render(request, "form.html", {"form": form, "title": "Add a product", "back": "products"})


@owner_required
def product_edit(request, pk):
    product = get_object_or_404(Product, pk=pk)
    form = ProductForm(request.POST or None, instance=product)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Saved {product.name}.")
        return redirect("product", pk=pk)
    return render(request, "form.html", {"form": form, "title": "Edit product", "back": "products"})


@owner_required
def categories(request):
    form = CategoryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        category = form.save()
        messages.success(request, f"Added {category.name}.")
        return redirect("categories")
    rows = Category.objects.annotate(count=Count("products", filter=Q(products__is_active=True)))
    return render(request, "catalog/categories.html", {"form": form, "categories": rows})


@owner_required
def category_edit(request, pk):
    form = CategoryForm(request.POST or None, instance=get_object_or_404(Category, pk=pk))
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("categories")
    return render(request, "form.html", {"form": form, "title": "Rename category", "back": "categories"})


@owner_required
@require_POST
def category_delete(request, pk):
    category = get_object_or_404(Category, pk=pk)
    if category.products.exists():
        messages.error(request, f"{category.name} still has products. Move them to another category first.")
    else:
        category.delete()
        messages.success(request, f"Deleted {category.name}.")
    return redirect("categories")


@owner_required
def product_export(request):
    return csvio.export_products()


@owner_required
def product_import(request):
    """Upload a file and see what it would do. The next view saves it."""
    form = ImportForm(request.POST or None, request.FILES or None)
    plan = None
    request.session.pop(IMPORT_KEY, None)
    if request.method == "POST" and form.is_valid():
        text = csvio.decode(form.cleaned_data["file"].read())
        plan = csvio.plan_import(text)
        if not plan.errors:
            request.session[IMPORT_KEY] = text
    return render(request, "catalog/import.html", {"form": form, "plan": plan, "columns": csvio.COLUMNS})


@owner_required
@require_POST
def product_import_confirm(request):
    text = request.session.pop(IMPORT_KEY, None)
    if text is None:
        messages.error(request, "Choose the file again.")
        return redirect("product_import")
    # Check again, because products may have changed since the preview.
    plan = csvio.plan_import(text)
    if plan.errors:
        return render(request, "catalog/import.html", {"form": ImportForm(), "plan": plan, "columns": csvio.COLUMNS})
    csvio.apply(plan, request.user)
    messages.success(request, f"Import finished: {len(plan.new)} added, {len(plan.changed)} updated.")
    return redirect("products")
