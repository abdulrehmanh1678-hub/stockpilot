from django.utils.functional import SimpleLazyObject

from .models import ShopSettings


def shop(request):
    return {"shop": SimpleLazyObject(ShopSettings.load)}
