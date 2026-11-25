"""The user model: email login, case-insensitive uniqueness, Argon2 hashes."""

from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError

User = get_user_model()

PASSWORD = "s3cret-pass-phrase"


@pytest.mark.django_db
def test_create_user_trims_and_lowercases_email() -> None:
    user = User.objects.create_user("  Yane@X.BG ", "Yane", PASSWORD)

    user.refresh_from_db()
    assert user.email == "yane@x.bg"
    assert user.display_name == "Yane"


@pytest.mark.django_db
def test_password_is_stored_as_argon2_hash() -> None:
    user = User.objects.create_user("yane@x.bg", "Yane", PASSWORD)

    user.refresh_from_db()
    assert user.password.startswith("argon2")
    assert user.check_password(PASSWORD)


@pytest.mark.django_db
def test_database_rejects_emails_differing_only_in_case() -> None:
    User.objects.create_user("yane@x.bg", "Yane", PASSWORD)

    # A plain `create` skips the manager's lowercasing, so only the database
    # constraint stands between the two rows.
    with pytest.raises(IntegrityError, match="user_email_ci_unique"):
        User.objects.create(email="Yane@X.bg", display_name="Other")


@pytest.mark.django_db
def test_createsuperuser_by_email(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", PASSWORD)

    call_command(
        "createsuperuser",
        email="Admin@X.bg",
        display_name="Admin",
        interactive=False,
        stdout=StringIO(),
    )

    admin = User.objects.get(email="admin@x.bg")
    assert admin.is_superuser
    assert admin.is_staff
    assert admin.check_password(PASSWORD)
