from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views

urlpatterns = [
    path("login", views.SignInView.as_view(), name="login"),
    path("logout", LogoutView.as_view(), name="logout"),
    path("people", views.people, name="people"),
    path("people/new", views.person_edit, name="person_new"),
    path("people/<int:pk>", views.person_edit, name="person_edit"),
    path("settings", views.shop_settings, name="shop_settings"),
]
