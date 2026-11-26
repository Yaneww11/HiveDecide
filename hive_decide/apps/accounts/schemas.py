from typing import Annotated

from ninja import Schema
from pydantic import StringConstraints

DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class RegisterIn(Schema):
    # The email is checked in the service, so a malformed one gets its own code.
    email: str
    display_name: DisplayName
    password: str


class UserOut(Schema):
    id: int
    email: str
    display_name: str


class LoginIn(Schema):
    email: str
    password: str


class RefreshIn(Schema):
    refresh: str


class TokenPairOut(Schema):
    access: str
    refresh: str
