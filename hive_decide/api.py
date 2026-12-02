from collections.abc import Mapping, Sequence
from typing import Any

from django.db import connection
from django.http import Http404, HttpRequest, HttpResponse
from ninja import NinjaAPI, Schema
from ninja.errors import AuthenticationError, ValidationError
from ninja_jwt.authentication import JWTAuth
from ninja_jwt.exceptions import AuthenticationFailed as JWTAuthenticationFailed

from hive_decide import errors
from hive_decide.apps.accounts.api import auth_router, me_router
from hive_decide.apps.decisions.api import tasks_router

STATUS_BY_SERVICE_ERROR: dict[type[errors.ServiceError], int] = {
    errors.InvalidInput: 422,
    errors.NotAuthenticated: 401,
    errors.PermissionDenied: 403,
    errors.NotFound: 404,
    errors.Conflict: 409,
}


def field_path(location: list[str | int]) -> str:
    """Turn a Ninja error location into the client's field path.

    Ninja prefixes the source ("body", "query", "path"...) and, for a body, the
    view's parameter name; the client only knows the field names below them.
    """
    source, *rest = location
    if source == "body":
        rest = rest[1:]
    return ".".join(str(part) for part in rest) or str(source)


def field_errors(validation_errors: list[dict[str, Any]]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for error in validation_errors:
        grouped.setdefault(field_path(list(error["loc"])), []).append(error["msg"])
    return grouped


class HealthOut(Schema):
    status: str
    database: bool


def create_api(urls_namespace: str = "api-1") -> NinjaAPI:
    """Build the API with its error handlers; tests build their own copy to mount test routes."""
    api = NinjaAPI(
        title="HiveDecide API",
        version="1",
        urls_namespace=urls_namespace,
        auth=JWTAuth(),
    )

    def error_response(
        request: HttpRequest,
        status: int,
        code: str,
        detail: str,
        errors_by_field: Mapping[str, Sequence[str | float]] | None = None,
    ) -> HttpResponse:
        body = {"code": code, "detail": detail, "errors": errors_by_field or {}}
        return api.create_response(request, body, status=status)

    @api.exception_handler(errors.ServiceError)
    def service_error(request: HttpRequest, exception: errors.ServiceError) -> HttpResponse:
        for error_class in type(exception).__mro__:
            if error_class in STATUS_BY_SERVICE_ERROR:
                status = STATUS_BY_SERVICE_ERROR[error_class]
                return error_response(
                    request, status, exception.code, exception.detail, exception.errors
                )
        # The base class or an unmapped subclass is a programming error: let it be a 500.
        raise exception

    @api.exception_handler(ValidationError)
    def validation_error(request: HttpRequest, exception: ValidationError) -> HttpResponse:
        return error_response(
            request,
            422,
            "validation_error",
            "The request body or parameters are invalid.",
            field_errors(exception.errors),
        )

    # JWTAuth raises its own AuthenticationFailed for a bad, expired or revoked
    # token, where a missing token gives Ninja's AuthenticationError.
    @api.exception_handler(AuthenticationError)
    @api.exception_handler(JWTAuthenticationFailed)
    def authentication_error(request: HttpRequest, exception: Exception) -> HttpResponse:
        return error_response(
            request, 401, "not_authenticated", "A valid access token is required."
        )

    # A fixed detail: get_object_or_404's message names the model.
    @api.exception_handler(Http404)
    def not_found(request: HttpRequest, exception: Http404) -> HttpResponse:
        return error_response(request, 404, "not_found", "Not found.")

    @api.get("/health", response=HealthOut, auth=None)
    def health(request: HttpRequest) -> HealthOut:
        """Liveness check that also confirms the database answers."""
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            database_ok = cursor.fetchone() == (1,)
        return HealthOut(status="ok", database=database_ok)

    return api


api = create_api()
api.add_router("/auth", auth_router)
api.add_router("/me", me_router)
api.add_router("/tasks", tasks_router)
