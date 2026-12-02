"""HTTP helpers and expected error bodies shared by the `decisions` API tests."""

from typing import Any

from django.contrib.auth import get_user_model
from django.test import Client
from ninja_jwt.tokens import AccessToken

from hive_decide.apps.decisions.models import Participant, Task

User = get_user_model()

TASKS_URL = "/api/v1/tasks"
EMPTY_MATRIX = {"alternatives": [], "criteria": [], "scores": []}

TASK_NOT_FOUND = {
    "code": "task_not_found",
    "detail": "No such task, or you are not a member of it.",
    "errors": {},
}
NOT_COORDINATOR = {
    "code": "not_coordinator",
    "detail": "Only the coordinator of the task may do this.",
    "errors": {},
}
TASK_NOT_DRAFT = {
    "code": "task_not_draft",
    "detail": "The task has started and can no longer be changed.",
    "errors": {},
}
TASK_NOT_ACTIVE = {
    "code": "task_not_active",
    "detail": "The task is not active.",
    "errors": {},
}

NOT_PARTICIPANT = {
    "code": "not_participant",
    "detail": "Only a participant of the task may do this.",
    "errors": {},
}
ITERATION_NOT_OPEN = {
    "code": "iteration_not_open",
    "detail": "The current iteration is not open for submissions.",
    "errors": {},
}


def invalid_input(errors: dict[str, list[str]]) -> dict[str, Any]:
    """The body of a `validation_error` the service raises for weights."""
    return {
        "code": "validation_error",
        "detail": "The request body or parameters are invalid.",
        "errors": errors,
    }


def make_user(email: str) -> Any:
    return User.objects.create_user(email, email.split("@")[0], "s3cret-pass-phrase")


def client_for(user: Any) -> Client:
    return Client(headers={"Authorization": f"Bearer {AccessToken.for_user(user)}"})


def create_task(user: Any, **payload: Any):
    body = {"name": "Choose a laptop", "group_method": "gcbim", **payload}
    return client_for(user).post(TASKS_URL, body, content_type="application/json")


def task_url(task_id: int) -> str:
    return f"{TASKS_URL}/{task_id}"


def join(task_id: int, user: Any) -> None:
    # The record is all membership needs; `test_participants_api` covers joining by code.
    Participant.objects.create(task_id=task_id, user=user)


def set_state(task_id: int, state: str) -> None:
    # Start and finish are later tickets; tests put the task in the state directly.
    Task.objects.filter(pk=task_id).update(state=state)
