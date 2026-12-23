from django.urls import path

from . import views

urlpatterns = [
    path("movements", views.movements, name="movements"),
    path("products/<int:pk>/stock", views.stock_adjust, name="stock_adjust"),
]
