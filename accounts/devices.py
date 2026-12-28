"""Remembers, in a signed cookie, which browsers have signed in with a name before.

It doesn't sign anyone in. It only decides whose wrong passwords are counted together.
"""

import secrets

from django.conf import settings
from django.utils.crypto import salted_hmac

COOKIE = "known_device"
MAX_AGE = 60 * 60 * 24 * 180


def _read(request):
    """{key of a name: device id} for the names this browser has signed in with."""
    value = request.get_signed_cookie(COOKIE, default="", salt=COOKIE, max_age=MAX_AGE) if request else ""
    return dict(pair.split(":", 1) for pair in value.split("|") if ":" in pair)


def _key(username):
    # Short, and it doesn't tell the next person at this browser who has used it.
    return salted_hmac(COOKIE, username.lower(), algorithm="sha256").hexdigest()[:16]


def known_device(request, username):
    return _read(request).get(_key(username), "")


def remember_device(request, response, username):
    known = _read(request)
    # Each sign-in moves its name to the end. A shared till remembers the last eight people.
    known[_key(username)] = known.pop(_key(username), None) or secrets.token_hex(16)
    response.set_signed_cookie(
        COOKIE,
        "|".join(f"{name}:{device}" for name, device in list(known.items())[-8:]),
        salt=COOKIE,
        max_age=MAX_AGE,
        httponly=True,
        samesite="Lax",
        secure=settings.SESSION_COOKIE_SECURE,
    )
