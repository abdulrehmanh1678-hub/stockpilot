from django.urls import path

from . import views

urlpatterns = [
    path("sell", views.sell, name="sell"),
    path("sell/search", views.sell_search, name="sell_search"),
    path("sell/checkout", views.sell_checkout, name="sell_checkout"),
    path("sales", views.sale_list, name="sales"),
    path("sales/<int:pk>", views.sale_detail, name="sale"),
    path("sales/<int:pk>/refund", views.sale_refund, name="sale_refund"),
]
