from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from ninja_jwt.exceptions import TokenError
from ninja_jwt.settings import api_settings
from ninja_jwt.tokens import RefreshToken

from hive_decide import errors

User = get_user_model()

EMAIL_TAKEN = "An account with this email already exists."
TOKEN_INVALID = "The refresh token is malformed, expired or already used."


def _is_email_clash(error: IntegrityError) -> bool:
    # Both email constraints ("user_email_ci_unique" and the column's own unique key)
    # contain "user_email"; any other constraint failure is not a taken email.
    constraint_name = getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)
    return constraint_name is not None and "user_email" in constraint_name


def register_user(email: str, display_name: str, password: str) -> AbstractBaseUser:
    """Create an account; the caller logs in separately."""
    email = User.objects.normalize_email(email)
    try:
        validate_email(email)
        # The validator accepts addresses longer than the column, which would be a 500.
        if len(email) > User._meta.get_field("email").max_length:
            raise ValidationError("Enter a valid email address.")
    except ValidationError as error:
        raise errors.InvalidInput(
            "email_invalid", "Enter a valid email address.", {"email": error.messages}
        ) from error
    # The unsaved user lets the similarity validator compare the password with the email.
    candidate = User(email=email, display_name=display_name)
    try:
        validate_password(password, candidate)
    except ValidationError as error:
        raise errors.InvalidInput(
            "password_invalid",
            "The password does not meet the requirements.",
            {"password": error.messages},
        ) from error
    # The savepoint keeps an outer transaction usable after a constraint error.
    try:
        with transaction.atomic():
            return User.objects.create_user(email, display_name, password)
    except IntegrityError as error:
        if not _is_email_clash(error):
            raise
        # Catching the database error, not checking first,
        # also covers two requests registering the same email at once.
        raise errors.Conflict(
            "email_taken",
            EMAIL_TAKEN,
            {"email": [EMAIL_TAKEN]},
        ) from error


def _token_pair(user: AbstractBaseUser) -> dict[str, str]:
    refresh = RefreshToken.for_user(user)
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


def login(email: str, password: str) -> dict[str, str]:
    """Check the credentials and issue an access/refresh pair."""
    # authenticate() also runs the password hasher for an unknown email, so the answer
    # takes the same time as a wrong password, and it refuses inactive users.
    user = authenticate(email=User.objects.normalize_email(email), password=password)
    if user is None:
        raise errors.NotAuthenticated("invalid_credentials", "The email or password is wrong.")
    return _token_pair(user)


def _token_invalid() -> errors.NotAuthenticated:
    return errors.NotAuthenticated("token_invalid", TOKEN_INVALID)


def _parse_refresh(refresh: str) -> RefreshToken:
    # RefreshToken() verifies the signature, expiry, type and blacklist in its constructor.
    try:
        return RefreshToken(refresh)
    except TokenError as error:
        raise _token_invalid() from error


def refresh_tokens(refresh: str) -> dict[str, str]:
    """Exchange a refresh token for a new pair; the old refresh token stops working."""
    presented = _parse_refresh(refresh)
    try:
        user = User.objects.get(pk=presented[api_settings.USER_ID_CLAIM], is_active=True)
    except User.DoesNotExist as error:
        raise _token_invalid() from error
    with transaction.atomic():
        _, newly_blacklisted = presented.blacklist()
        # Two requests with the same token can both pass the check in the constructor;
        # only the one that inserted the blacklist row may rotate it.
        if not newly_blacklisted:
            raise _token_invalid()
        return _token_pair(user)


def logout(user: AbstractBaseUser, refresh: str) -> None:
    """Blacklist the caller's own refresh token."""
    token = _parse_refresh(refresh)
    # The claim is an int for an integer primary key, so compare as strings to be safe.
    if str(token[api_settings.USER_ID_CLAIM]) != str(user.pk):
        raise errors.PermissionDenied(
            "token_not_owned", "The refresh token belongs to another user."
        )
    # blacklist() may first insert the outstanding-token row, then the blacklist row.
    with transaction.atomic():
        token.blacklist()
