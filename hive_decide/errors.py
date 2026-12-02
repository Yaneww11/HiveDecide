"""Errors that services raise; `hive_decide.api` maps each class to an HTTP status.

Nothing here knows about HTTP, so services stay usable outside a request.
"""

from collections.abc import Mapping, Sequence


class ServiceError(Exception):
    """A business rule refused the request.

    `code` is a stable snake_case string the frontend translates, `detail` is
    English for developers, `errors` maps a field path to its messages, or to the
    offending value when the frontend needs it to build its own message (`cr_too_high`).
    """

    def __init__(
        self,
        code: str,
        detail: str,
        errors: Mapping[str, Sequence[str | float]] | None = None,
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.errors = errors or {}


class InvalidInput(ServiceError):
    """The input is well-formed but breaks a rule."""


class NotAuthenticated(ServiceError):
    """The caller's identity is missing or could not be confirmed."""


class PermissionDenied(ServiceError):
    """The caller is known but may not do this."""


class NotFound(ServiceError):
    """The object does not exist, or the caller may not know it exists."""


class Conflict(ServiceError):
    """The request clashes with the current state, such as a taken email."""
