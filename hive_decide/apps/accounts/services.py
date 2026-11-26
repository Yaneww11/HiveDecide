from django.contrib.auth import get_user_model
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction

from hive_decide import errors

User = get_user_model()

EMAIL_TAKEN = "An account with this email already exists."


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
