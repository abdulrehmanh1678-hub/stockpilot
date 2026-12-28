from django.urls import path

from . import views

urlpatterns = [
    path("suppliers", views.suppliers, name="suppliers"),
    path("suppliers/new", views.supplier_edit, name="supplier_new"),
    path("suppliers/<int:pk>", views.supplier_edit, name="supplier_edit"),
    path("orders", views.orders, name="orders"),
    path("orders/new", views.order_new, name="order_new"),
    path("orders/<int:pk>", views.order_detail, name="order"),
    path("orders/<int:pk>/lines", views.order_lines, name="order_lines"),
    path("orders/<int:pk>/place", views.order_place, name="order_place"),
    path("orders/<int:pk>/cancel", views.order_cancel, name="order_cancel"),
    path("orders/<int:pk>/close", views.order_close, name="order_close"),
    path("orders/<int:pk>/receive", views.order_receive, name="order_receive"),
    path("reorder", views.reorder, name="reorder"),
    path("reorder/<int:pk>", views.reorder_draft, name="reorder_draft"),
]
