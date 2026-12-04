from io import StringIO

import pytest
from apps.accounts.models import PlatformSupportGrant, User
from apps.accounts.site_owner import is_site_owner
from asgiref.sync import async_to_sync
from django.core.management import CommandError, call_command
from django.urls import reverse
from django.utils import timezone

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]

USERNAME = "accounts-operator-test"
PASSWORD = "Synthetic operator test passphrase with 7 words"


def test_noninteractive_superuser_and_admin_access(monkeypatch, client, settings):
    monkeypatch.setenv("DJANGO_SUPERUSER_USERNAME", USERNAME)
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", PASSWORD)
    monkeypatch.delenv("DJANGO_SUPERUSER_EMAIL", raising=False)
    output = StringIO()

    call_command("createsuperuser", interactive=False, stdout=output)

    user = User.objects.get(username=USERNAME)
    assert user.email is None
    assert user.is_staff and user.is_superuser and user.is_active
    assert user.check_password(PASSWORD)
    assert f"User ID: {user.pk}\n" in output.getvalue()
    assert output.getvalue().splitlines()[-1] == f"SITE_OWNER_USER_ID={user.pk}"
    assert PASSWORD not in output.getvalue()
    settings.SITE_OWNER_USER_ID = user.pk
    response = client.post(reverse("admin:login"), {"username": USERNAME, "password": PASSWORD})
    assert response.status_code == 302
    assert client.get(reverse("admin:accounts_user_changelist")).status_code == 200
    assert client.get(reverse("admin:accounts_user_add")).status_code == 403
    assert client.get(reverse("admin:accounts_user_delete", args=[user.pk])).status_code == 403


def test_interactive_superuser_does_not_prompt_for_email(monkeypatch):
    class Terminal(StringIO):
        def isatty(self):
            return True

    inputs = iter([USERNAME])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    monkeypatch.setattr("getpass.getpass", lambda *_: PASSWORD)

    output = StringIO()
    call_command("createsuperuser", stdin=Terminal(), stdout=output)

    user = User.objects.get(username=USERNAME)
    assert user.email is None
    assert output.getvalue().splitlines()[-1] == f"SITE_OWNER_USER_ID={user.pk}"


@pytest.mark.parametrize("password", [None, "password", "1" * 25])
def test_command_rejects_missing_or_weak_password(monkeypatch, password):
    if password is None:
        monkeypatch.delenv("DJANGO_SUPERUSER_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", password)

    output = StringIO()
    with pytest.raises(CommandError):
        call_command("createsuperuser", interactive=False, username=USERNAME, stdout=output)

    assert not User.objects.filter(username=USERNAME).exists()
    assert "User ID:" not in output.getvalue()
    assert "SITE_OWNER_USER_ID=" not in output.getvalue()


def test_interactive_password_validation_cannot_be_bypassed(monkeypatch):
    class Terminal(StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr("getpass.getpass", lambda *_: "1" * 25)
    monkeypatch.setattr("builtins.input", lambda _: "y")

    with pytest.raises(CommandError):
        call_command(
            "createsuperuser",
            username=USERNAME,
            stdin=Terminal(),
            stdout=StringIO(),
            stderr=StringIO(),
        )

    assert not User.objects.filter(username=USERNAME).exists()


def test_command_rejects_duplicate_username(monkeypatch):
    User.objects.create_superuser(USERNAME, password=PASSWORD)
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", PASSWORD)

    output = StringIO()
    with pytest.raises(CommandError, match="already taken"):
        call_command("createsuperuser", interactive=False, username=USERNAME, stdout=output)

    assert User.objects.filter(username=USERNAME).count() == 1
    assert "User ID:" not in output.getvalue()
    assert "SITE_OWNER_USER_ID=" not in output.getvalue()


@pytest.mark.parametrize("field", ["is_staff", "is_superuser", "is_active"])
def test_superuser_manager_rejects_invalid_privileges(field):
    with pytest.raises(ValueError, match=field):
        User.objects.create_superuser(USERNAME, password=PASSWORD, **{field: False})
    assert not User.objects.filter(username=USERNAME).exists()


def test_superuser_manager_rejects_public_identity_and_public_privilege_flags():
    with pytest.raises(ValueError, match="public identities"):
        User.objects.create_superuser(USERNAME, email="staff@example.invalid", password=PASSWORD)
    with pytest.raises(ValueError, match="non-retired"):
        User.objects.create_user(is_staff=True)
    assert not User.objects.filter(username=USERNAME).exists()


def test_async_superuser_manager_uses_same_validation():
    manager = async_to_sync(User.objects.acreate_superuser)
    with pytest.raises(ValueError, match="is_staff"):
        manager(USERNAME, password=PASSWORD, is_staff=False)

    user = manager(USERNAME, password=PASSWORD)
    assert user.email is None and user.is_superuser and user.check_password(PASSWORD)


def test_staff_and_non_owner_superuser_cannot_use_admin(client, settings):
    owner = User.objects.create_superuser(username="intended-site-owner", password=PASSWORD)
    other = User.objects.create_superuser(username="different-site-superuser", password=PASSWORD)
    settings.SITE_OWNER_USER_ID = None
    client.force_login(owner)
    assert client.get(reverse("admin:index")).status_code == 302
    settings.SITE_OWNER_USER_ID = owner.pk
    client.force_login(other)
    assert client.get(reverse("admin:index")).status_code == 302
    client.logout()
    login = client.post(reverse("admin:login"), {"username": other.username, "password": PASSWORD})
    assert login.status_code == 200
    assert client.get(reverse("admin:index")).status_code == 302


def test_command_leaves_owner_and_support_settings_and_environment_file_untouched(
    monkeypatch,
    settings,
    tmp_path,
):
    owner = User.objects.create_superuser(username="configured-owner", password=PASSWORD)
    settings.SITE_OWNER_USER_ID = owner.pk
    settings.PLATFORM_SUPPORT_ENABLED = False
    monkeypatch.chdir(tmp_path)
    config = tmp_path / ".env"
    original = f"SITE_OWNER_USER_ID={owner.pk}\nPLATFORM_SUPPORT_ENABLED=false\n"
    config.write_text(original)
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", PASSWORD)
    output = StringIO()
    call_command("createsuperuser", interactive=False, username=USERNAME, stdout=output)
    created = User.objects.get(username=USERNAME)

    assert output.getvalue() == (
        "Superuser created successfully.\n"
        f"User ID: {created.pk}\n\n"
        "To configure this account as the ServiceFlow site owner,\n"
        "add the following line to your environment configuration:\n\n"
        f"SITE_OWNER_USER_ID={created.pk}\n"
    )
    assert config.read_text() == original
    assert settings.SITE_OWNER_USER_ID == owner.pk
    assert not settings.PLATFORM_SUPPORT_ENABLED
    assert not PlatformSupportGrant.objects.filter(pk=created.pk).exists()


def test_non_tty_skip_and_quiet_success_never_print_an_id(monkeypatch):
    skipped = StringIO()
    call_command("createsuperuser", stdin=StringIO(), stdout=skipped)
    assert "skipped" in skipped.getvalue()
    assert "User ID:" not in skipped.getvalue()
    assert not User.objects.filter(username=USERNAME).exists()

    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", PASSWORD)
    quiet = StringIO()
    call_command("createsuperuser", interactive=False, username=USERNAME, verbosity=0, stdout=quiet)
    assert User.objects.filter(username=USERNAME).exists()
    assert quiet.getvalue() == ""


def test_inactive_or_retired_configured_owner_is_denied(client, settings):
    owner = User.objects.create_superuser(username="unavailable-site-owner", password=PASSWORD)
    settings.SITE_OWNER_USER_ID = owner.pk
    client.force_login(owner)
    assert client.get(reverse("admin:index")).status_code == 200
    owner.retired_at = timezone.now()
    # The database prevents a retired row from retaining elevated flags.
    assert not is_site_owner(owner)
    User.objects.filter(pk=owner.pk).update(is_active=False)
    assert client.get(reverse("admin:index")).status_code == 302
