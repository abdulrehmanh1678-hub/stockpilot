from django.contrib import messages
from django.contrib.auth.views import LoginView
from django.shortcuts import get_object_or_404, redirect, render

from .devices import remember_device
from .forms import PersonForm, ShopForm, SignInForm
from .models import ShopSettings, User
from .permissions import owner_required


class SignInView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = SignInForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        remember_device(self.request, response, form.get_user().username)
        return response


@owner_required
def people(request):
    return render(request, "accounts/people.html", {"people": User.objects.order_by("-is_active", "username")})


@owner_required
def person_edit(request, pk=None):
    person = get_object_or_404(User, pk=pk) if pk else None
    form = PersonForm(request.POST or None, instance=person)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        messages.success(request, f"Saved {saved.display_name}.")
        return redirect("people")
    title = f"Edit {person.username}" if person else "Add a person"
    return render(request, "form.html", {"form": form, "title": title, "back": "people"})


@owner_required
def shop_settings(request):
    form = ShopForm(request.POST or None, instance=ShopSettings.load())
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Settings saved.")
        return redirect("shop_settings")
    return render(request, "form.html", {"form": form, "title": "Shop settings"})
