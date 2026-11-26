"""Token, refresh and logout through the HTTP client, checking status and the full body."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from ninja_jwt.tokens import AccessToken, RefreshToken

User = get_user_model()

PASSWORD = "s3cret-pass-phrase"
REGISTER_URL = "/api/v1/auth/register"
TOKEN_URL = "/api/v1/auth/token"
REFRESH_URL = "/api/v1/auth/token/refresh"
LOGOUT_URL = "/api/v1/auth/logout"
ME_URL = "/api/v1/me"

INVALID_CREDENTIALS = {
    "code": "invalid_credentials",
    "detail": "The email or password is wrong.",
    "errors": {},
}
TOKEN_INVALID = {
    "code": "token_invalid",
    "detail": "The refresh token is malformed, expired or already used.",
    "errors": {},
}


def post(url: str, payload: dict[str, str], access: str | None = None):
    headers = {"Authorization": f"Bearer {access}"} if access else {}
    return Client().post(url, payload, content_type="application/json", headers=headers)


def login(email: str = "yane@x.bg", password: str = PASSWORD):
    return post(TOKEN_URL, {"email": email, "password": password})


def me(access: str):
    return Client().get(ME_URL, headers={"Authorization": f"Bearer {access}"})


@pytest.fixture
def user():
    return User.objects.create_user("yane@x.bg", "Yane", PASSWORD)


@pytest.mark.django_db
def test_full_flow_register_token_me_refresh_old_refresh_rejected_logout() -> None:
    registered = post(
        REGISTER_URL, {"email": "yane@x.bg", "display_name": "Yane", "password": PASSWORD}
    )
    assert registered.status_code == 201

    pair = login()
    assert pair.status_code == 200
    assert set(pair.json()) == {"access", "refresh"}
    profile = me(pair.json()["access"])
    assert profile.status_code == 200
    assert profile.json()["email"] == "yane@x.bg"

    rotated = post(REFRESH_URL, {"refresh": pair.json()["refresh"]})
    assert rotated.status_code == 200
    assert me(rotated.json()["access"]).status_code == 200
    reused = post(REFRESH_URL, {"refresh": pair.json()["refresh"]})
    assert reused.status_code == 401
    assert reused.json() == TOKEN_INVALID

    new_refresh = rotated.json()["refresh"]
    out = post(LOGOUT_URL, {"refresh": new_refresh}, access=rotated.json()["access"])
    assert out.status_code == 204
    after_logout = post(REFRESH_URL, {"refresh": new_refresh})
    assert after_logout.status_code == 401
    assert after_logout.json() == TOKEN_INVALID


@pytest.mark.django_db
@pytest.mark.parametrize("email", ["yane@x.bg", "Yane@X.BG", "  YANE@x.bg "])
def test_login_ignores_email_case_and_surrounding_spaces(user, email: str) -> None:
    response = login(email=email)

    assert response.status_code == 200
    access = AccessToken(response.json()["access"])
    assert access["user_id"] == user.id


@pytest.mark.django_db
def test_login_with_an_unknown_email_gives_invalid_credentials() -> None:
    response = login(email="nobody@x.bg")

    assert response.status_code == 401
    assert response.json() == INVALID_CREDENTIALS


@pytest.mark.django_db
def test_login_with_a_wrong_password_gives_the_same_error(user) -> None:
    response = login(password="wrong-password")

    assert response.status_code == 401
    assert response.json() == INVALID_CREDENTIALS


@pytest.mark.django_db
def test_login_of_an_inactive_user_gives_invalid_credentials(user) -> None:
    user.is_active = False
    user.save()

    response = login()

    assert response.status_code == 401
    assert response.json() == INVALID_CREDENTIALS


@pytest.mark.django_db
def test_login_with_missing_fields_gives_validation_error() -> None:
    response = post(TOKEN_URL, {})

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert set(response.json()["errors"]) == {"email", "password"}


@pytest.mark.django_db
def test_refresh_gives_a_new_pair_for_the_same_user(user) -> None:
    old = login().json()

    response = post(REFRESH_URL, {"refresh": old["refresh"]})

    assert response.status_code == 200
    new = response.json()
    assert new["refresh"] != old["refresh"]
    assert RefreshToken(new["refresh"])["user_id"] == user.id
    assert AccessToken(new["access"])["user_id"] == user.id


@pytest.mark.django_db
def test_refresh_with_an_expired_token_gives_token_invalid(user) -> None:
    token = RefreshToken.for_user(user)
    token.set_exp(lifetime=-timedelta(seconds=1))

    response = post(REFRESH_URL, {"refresh": str(token)})

    assert response.status_code == 401
    assert response.json() == TOKEN_INVALID


@pytest.mark.django_db
@pytest.mark.parametrize("refresh", ["not-a-jwt", ""])
def test_refresh_with_a_malformed_token_gives_token_invalid(refresh: str) -> None:
    response = post(REFRESH_URL, {"refresh": refresh})

    assert response.status_code == 401
    assert response.json() == TOKEN_INVALID


@pytest.mark.django_db
def test_refresh_with_an_access_token_gives_token_invalid(user) -> None:
    access = login().json()["access"]

    response = post(REFRESH_URL, {"refresh": access})

    assert response.status_code == 401
    assert response.json() == TOKEN_INVALID


@pytest.mark.django_db
def test_refresh_with_a_token_of_a_deleted_user_gives_token_invalid(user) -> None:
    refresh = login().json()["refresh"]
    user.delete()

    response = post(REFRESH_URL, {"refresh": refresh})

    assert response.status_code == 401
    assert response.json() == TOKEN_INVALID


@pytest.mark.django_db
def test_refresh_without_a_body_field_gives_validation_error() -> None:
    response = post(REFRESH_URL, {})

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert set(response.json()["errors"]) == {"refresh"}


@pytest.mark.django_db
def test_logout_blacklists_the_refresh_token_and_keeps_the_access_token_working(user) -> None:
    pair = login().json()

    response = post(LOGOUT_URL, {"refresh": pair["refresh"]}, access=pair["access"])

    assert response.status_code == 204
    assert response.content == b""
    assert post(REFRESH_URL, {"refresh": pair["refresh"]}).json() == TOKEN_INVALID
    # Access tokens are stateless: they simply run out after 30 minutes.
    assert me(pair["access"]).status_code == 200


@pytest.mark.django_db
def test_logout_without_an_access_token_gives_not_authenticated(user) -> None:
    pair = login().json()

    response = post(LOGOUT_URL, {"refresh": pair["refresh"]})

    assert response.status_code == 401
    assert response.json() == {
        "code": "not_authenticated",
        "detail": "A valid access token is required.",
        "errors": {},
    }
    # Nothing was blacklisted.
    assert post(REFRESH_URL, {"refresh": pair["refresh"]}).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("refresh", ["not-a-jwt", ""])
def test_logout_with_a_malformed_refresh_gives_token_invalid(user, refresh: str) -> None:
    access = login().json()["access"]

    response = post(LOGOUT_URL, {"refresh": refresh}, access=access)

    assert response.status_code == 401
    assert response.json() == TOKEN_INVALID


@pytest.mark.django_db
def test_logout_with_an_already_blacklisted_refresh_gives_token_invalid(user) -> None:
    pair = login().json()
    post(LOGOUT_URL, {"refresh": pair["refresh"]}, access=pair["access"])

    response = post(LOGOUT_URL, {"refresh": pair["refresh"]}, access=pair["access"])

    assert response.status_code == 401
    assert response.json() == TOKEN_INVALID


@pytest.mark.django_db
def test_logout_with_another_users_refresh_gives_token_not_owned(user) -> None:
    other = User.objects.create_user("other@x.bg", "Other", PASSWORD)
    others_refresh = str(RefreshToken.for_user(other))
    access = login().json()["access"]

    response = post(LOGOUT_URL, {"refresh": others_refresh}, access=access)

    assert response.status_code == 403
    assert response.json() == {
        "code": "token_not_owned",
        "detail": "The refresh token belongs to another user.",
        "errors": {},
    }
    # The other user's token was left alone.
    assert post(REFRESH_URL, {"refresh": others_refresh}).status_code == 200


@pytest.mark.django_db
def test_refresh_of_an_inactive_user_gives_token_invalid(user) -> None:
    refresh = login().json()["refresh"]
    user.is_active = False
    user.save()

    response = post(REFRESH_URL, {"refresh": refresh})

    assert response.status_code == 401
    assert response.json() == TOKEN_INVALID


@pytest.mark.django_db
def test_logout_with_an_expired_refresh_gives_token_invalid(user) -> None:
    access = login().json()["access"]
    expired = RefreshToken.for_user(user)
    expired.set_exp(lifetime=-timedelta(seconds=1))

    response = post(LOGOUT_URL, {"refresh": str(expired)}, access=access)

    assert response.status_code == 401
    assert response.json() == TOKEN_INVALID


@pytest.mark.django_db
def test_logout_with_an_access_token_as_the_refresh_gives_token_invalid(user) -> None:
    access = login().json()["access"]

    response = post(LOGOUT_URL, {"refresh": access}, access=access)

    assert response.status_code == 401
    assert response.json() == TOKEN_INVALID
