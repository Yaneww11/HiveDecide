"""Register and /me through the HTTP client, checking status and the full body."""

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from ninja_jwt.tokens import AccessToken

User = get_user_model()

PASSWORD = "s3cret-pass-phrase"
REGISTER_URL = "/api/v1/auth/register"
ME_URL = "/api/v1/me"


def register(**overrides: str):
    payload = {"email": "yane@x.bg", "display_name": "Yane", "password": PASSWORD, **overrides}
    return Client().post(REGISTER_URL, payload, content_type="application/json")


@pytest.mark.django_db
def test_register_creates_the_user_and_returns_it_without_tokens() -> None:
    response = register()

    user = User.objects.get(email="yane@x.bg")
    assert response.status_code == 201
    assert response.json() == {"id": user.id, "email": "yane@x.bg", "display_name": "Yane"}
    assert user.check_password(PASSWORD)


@pytest.mark.django_db
def test_register_trims_and_lowercases_the_email() -> None:
    response = register(email="  Yane@X.BG ")

    assert response.status_code == 201
    assert response.json()["email"] == "yane@x.bg"
    assert User.objects.filter(email="yane@x.bg").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("email", ["not-an-email", "yane@", "@x.bg", "a b@x.bg", ""])
def test_register_rejects_a_malformed_email(email: str) -> None:
    response = register(email=email)

    assert response.status_code == 422
    assert response.json() == {
        "code": "email_invalid",
        "detail": "Enter a valid email address.",
        "errors": {"email": ["Enter a valid email address."]},
    }
    assert not User.objects.exists()


@pytest.mark.django_db
def test_register_rejects_an_email_longer_than_the_column() -> None:
    # Well-formed by the validator's rules, but longer than the 254-character column.
    long_email = f"yane@{'a' * 60}.{'b' * 60}.{'c' * 60}.{'d' * 60}.{'e' * 60}.bg"
    assert len(long_email) > 254

    response = register(email=long_email)

    assert response.status_code == 422
    assert response.json()["code"] == "email_invalid"
    assert not User.objects.exists()


@pytest.mark.django_db
def test_register_rejects_a_weak_password_with_the_messages_of_all_four_validators() -> None:
    response = register(email="12345@x.bg", password="12345")

    assert response.status_code == 422
    assert response.json() == {
        "code": "password_invalid",
        "detail": "The password does not meet the requirements.",
        "errors": {
            "password": [
                "The password is too similar to the email address.",
                "This password is too short. It must contain at least 8 characters.",
                "This password is too common.",
                "This password is entirely numeric.",
            ]
        },
    }
    assert not User.objects.exists()


@pytest.mark.django_db
def test_register_rejects_a_password_similar_to_the_email() -> None:
    response = register(email="yane.yanev@x.bg", password="yane.yanev")

    assert response.status_code == 422
    assert response.json()["code"] == "password_invalid"
    assert (
        "The password is too similar to the email address."
        in (response.json()["errors"]["password"])
    )


@pytest.mark.django_db
@pytest.mark.parametrize("email", ["yane@x.bg", "Yane@X.BG", " YANE@x.bg "])
def test_register_rejects_a_taken_email_in_any_case(email: str) -> None:
    # There is no "exists" pre-check: the constraint error is what answers 409, so a
    # sequential duplicate takes the same path as two requests racing.
    register()

    response = register(email=email, display_name="Other")

    assert response.status_code == 409
    assert response.json() == {
        "code": "email_taken",
        "detail": "An account with this email already exists.",
        "errors": {"email": ["An account with this email already exists."]},
    }
    assert User.objects.count() == 1


@pytest.mark.django_db
def test_register_with_missing_and_too_long_fields_gives_validation_error() -> None:
    response = Client().post(
        REGISTER_URL, {"display_name": "x" * 101}, content_type="application/json"
    )

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert set(body["errors"]) == {"email", "display_name", "password"}
    assert not User.objects.exists()


@pytest.mark.django_db
def test_register_rejects_a_blank_display_name() -> None:
    response = register(display_name="   ")

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert set(response.json()["errors"]) == {"display_name"}


@pytest.mark.django_db
def test_register_output_lists_only_the_public_fields() -> None:
    response = register()

    assert set(response.json()) == {"id", "email", "display_name"}


@pytest.mark.django_db
def test_me_returns_the_callers_profile() -> None:
    user = User.objects.create_user("yane@x.bg", "Yane", PASSWORD)
    User.objects.create_user("other@x.bg", "Other", PASSWORD)
    token = AccessToken.for_user(user)

    response = Client().get(ME_URL, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.json() == {"id": user.id, "email": "yane@x.bg", "display_name": "Yane"}


def test_me_without_a_token_gives_401_not_authenticated() -> None:
    response = Client().get(ME_URL)

    assert response.status_code == 401
    assert response.json() == {
        "code": "not_authenticated",
        "detail": "A valid access token is required.",
        "errors": {},
    }


def test_me_with_a_malformed_token_gives_401_not_authenticated() -> None:
    response = Client().get(ME_URL, headers={"Authorization": "Bearer not-a-jwt"})

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"
