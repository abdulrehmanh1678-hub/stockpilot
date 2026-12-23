from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("reports/sales", views.sales_report, name="sales_report"),
    path("reports/stock", views.stock_report, name="stock_report"),
]
