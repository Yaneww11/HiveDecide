"""Every error leaves the API as {"code", "detail", "errors"} with the mapped status."""

import pytest
from django.http import Http404, HttpRequest
from ninja import Router, Schema
from ninja.testing import TestClient

from hive_decide import errors
from hive_decide.api import create_api

router = Router(auth=None)


@router.get("/raise/{name}")
def raise_service_error(request: HttpRequest, name: str) -> None:
    error_class = getattr(errors, name)
    raise error_class("some_code", "Something went wrong.", {"field": ["Bad value."]})


@router.get("/missing")
def missing(request: HttpRequest) -> None:
    raise Http404("No Task matches the given query.")


class CriterionIn(Schema):
    name: str


class TaskIn(Schema):
    title: str
    criteria: list[CriterionIn]


@router.post("/tasks")
def create_task(request: HttpRequest, payload: TaskIn) -> None:
    return None


protected_router = Router()


@protected_router.get("/ping")
def protected_ping(request: HttpRequest) -> dict[str, str]:
    return {"pong": "yes"}


test_api = create_api(urls_namespace="test-errors")
test_api.add_router("/test", router)
test_api.add_router("/protected", protected_router)
client = TestClient(test_api)


@pytest.mark.parametrize(
    ("name", "status"),
    [
        ("InvalidInput", 422),
        ("NotAuthenticated", 401),
        ("PermissionDenied", 403),
        ("NotFound", 404),
        ("Conflict", 409),
    ],
)
def test_service_error_gets_its_status_and_full_body(name, status):
    response = client.get(f"/test/raise/{name}")

    assert response.status_code == status
    assert response.json() == {
        "code": "some_code",
        "detail": "Something went wrong.",
        "errors": {"field": ["Bad value."]},
    }


def test_schema_error_gives_errors_keyed_by_field_path():
    response = client.post("/test/tasks", json={"criteria": [{"name": "Price"}, {}]})

    assert response.status_code == 422
    assert response.json() == {
        "code": "validation_error",
        "detail": "The request body or parameters are invalid.",
        "errors": {
            "title": ["Field required"],
            "criteria.1.name": ["Field required"],
        },
    }


NOT_AUTHENTICATED = {
    "code": "not_authenticated",
    "detail": "A valid access token is required.",
    "errors": {},
}


def test_protected_route_without_token_gives_401_not_authenticated():
    response = client.get("/protected/ping")

    assert response.status_code == 401
    assert response.json() == NOT_AUTHENTICATED


def test_protected_route_with_invalid_token_gives_401_not_authenticated():
    response = client.get("/protected/ping", headers={"Authorization": "Bearer not-a-jwt"})

    assert response.status_code == 401
    assert response.json() == NOT_AUTHENTICATED


def test_http404_gives_not_found():
    response = client.get("/test/missing")

    assert response.status_code == 404
    assert response.json() == {
        "code": "not_found",
        "detail": "Not found.",
        "errors": {},
    }


def test_missing_body_is_keyed_as_body_not_by_the_view_parameter():
    response = client.post("/test/tasks")

    assert response.status_code == 422
    assert response.json()["errors"] == {"body": ["Field required"]}
