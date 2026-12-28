from datetime import timedelta

import pytest
from django.core.management import CommandError, call_command
from django.test import Client
from django.utils import timezone

from accounts.models import LoginFailure, ShopSettings, User

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db


def sign_in(client, username="sam", password=PASSWORD):
    return client.post("/login", {"username": username, "password": password})


def test_signing_in_and_out(client, staff):
    assert sign_in(client).url == "/"
    assert client.post("/logout").status_code == 302
    assert client.get("/").status_code == 302


def test_sign_in_does_not_follow_a_link_to_another_site(client, staff):
    answer = client.post("/login", {"username": "sam", "password": PASSWORD, "next": "https://evil.example/"})
    assert answer.url == "/"


def test_guessing_passwords_is_slowed_down(client, staff, settings):
    settings.LOGIN_MAX_FAILURES = 3
    for name in ("sam", "SAM", "sam"):
        sign_in(client, name, "wrong")
    assert b"Too many wrong passwords" in sign_in(client).content  # even the right one waits
    LoginFailure.objects.update(at=timezone.now() - timedelta(minutes=settings.LOGIN_FAILURE_WINDOW_MINUTES + 1))
    assert sign_in(client).status_code == 302


def test_a_stranger_cannot_lock_someone_out_of_their_own_till(client, staff, owner, settings):
    settings.LOGIN_MAX_FAILURES = 3
    sign_in(client)
    client.post("/logout")
    stranger = Client()
    for _ in range(5):
        sign_in(stranger, password="wrong")
    assert b"Too many wrong passwords" in sign_in(stranger).content
    assert b"Too many wrong passwords" in sign_in(Client()).content  # a new browser has to wait as well
    assert sign_in(client).status_code == 302  # the till that sam uses every day does not

    # The till has a count of its own, and only for the names that signed in there.
    client.post("/logout")
    for _ in range(3):
        sign_in(client, password="wrong")
    assert b"Too many wrong passwords" in sign_in(client).content
    for _ in range(3):
        sign_in(stranger, "olive", "wrong")
    assert b"Too many wrong passwords" in sign_in(client, "olive").content


def test_the_till_remembers_the_last_eight_people(client, settings):
    for number in range(9):
        User.objects.create_user(f"person{number}", password=PASSWORD)
        sign_in(client, f"person{number}")
        client.post("/logout")
    sign_in(client, "person1")
    names = client.cookies["known_device"].value
    assert names.count("|") == 7
    assert "person" not in names
    # A cookie that was made up or changed counts for nothing.
    client.cookies["known_device"] = names.replace(":", ";", 1)
    client.post("/logout")
    assert sign_in(client, "person1").status_code == 302


def test_a_good_sign_in_clears_the_count(client, staff):
    sign_in(client, password="wrong")
    sign_in(client)
    assert not LoginFailure.objects.exists()


PERSON = {"username": "kit", "first_name": "Kit", "last_name": "", "role": "staff", "is_active": "on"}


def test_adding_and_editing_a_person(as_owner, client):
    assert b"too common" in as_owner.post("/people/new", {**PERSON, "password": "password123"}).content
    assert b"required" in as_owner.post("/people/new", PERSON).content
    as_owner.post("/people/new", {**PERSON, "password": PASSWORD})
    kit = User.objects.get(username="kit")
    assert kit.check_password(PASSWORD)
    as_owner.post(f"/people/{kit.pk}", {**PERSON, "first_name": "Kitty", "password": ""})
    kit.refresh_from_db()
    assert kit.first_name == "Kitty"
    assert kit.check_password(PASSWORD)  # an empty box keeps the old one


def test_the_last_owner_cannot_be_removed(as_owner, owner):
    form = {**PERSON, "username": "olive"}
    assert b"only owner" in as_owner.post(f"/people/{owner.pk}", form).content
    assert b"only owner" in as_owner.post(f"/people/{owner.pk}", {**form, "role": "owner", "is_active": ""}).content
    User.objects.create_user("second", password=PASSWORD, role="owner")
    assert as_owner.post(f"/people/{owner.pk}", form).status_code == 302


def test_shop_settings(as_owner):
    form = {"name": "Corner", "currency": "Rs", "tax_rate": "17", "staff_discount_limit": "5"}
    assert as_owner.post("/settings", form).status_code == 302
    shop = ShopSettings.load()
    assert (shop.name, shop.tax_rate, ShopSettings.objects.count()) == ("Corner", 17, 1)
    assert b"less than or equal to 100" in as_owner.post("/settings", {**form, "tax_rate": "170"}).content


def test_create_owner_command(monkeypatch):
    monkeypatch.setenv("OWNER_PASSWORD", "short")
    with pytest.raises(CommandError, match="too short"):
        call_command("create_owner", "boss")
    monkeypatch.setenv("OWNER_PASSWORD", PASSWORD)
    call_command("create_owner", "boss")
    assert User.objects.get(username="boss").is_owner
    with pytest.raises(CommandError, match="already"):
        call_command("create_owner", "boss")
