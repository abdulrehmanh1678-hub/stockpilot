from functools import wraps

from django.core.exceptions import PermissionDenied


def owner_required(view):
    """Allow owners only. Signed-out visitors never get here: LoginRequiredMiddleware stops them."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not getattr(request.user, "is_owner", False):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper
