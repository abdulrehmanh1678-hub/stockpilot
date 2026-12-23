from django.urls import path

from . import views

urlpatterns = [
    path("products", views.product_list, name="products"),
    path("products/new", views.product_new, name="product_new"),
    path("products/export.csv", views.product_export, name="product_export"),
    path("products/import", views.product_import, name="product_import"),
    path("products/import/confirm", views.product_import_confirm, name="product_import_confirm"),
    path("products/<int:pk>", views.product_detail, name="product"),
    path("products/<int:pk>/edit", views.product_edit, name="product_edit"),
    path("categories", views.categories, name="categories"),
    path("categories/<int:pk>", views.category_edit, name="category_edit"),
    path("categories/<int:pk>/delete", views.category_delete, name="category_delete"),
]
