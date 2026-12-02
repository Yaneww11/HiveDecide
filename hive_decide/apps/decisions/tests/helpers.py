"""HTTP helpers and expected error bodies shared by the `decisions` API tests."""

from typing import Any

from django.contrib.auth import get_user_model
from django.test import Client
from ninja_jwt.tokens import AccessToken

from hive_decide.apps.decisions.models import Iteration, IterationState, Participant, Task

User = get_user_model()

TASKS_URL = "/api/v1/tasks"
EMPTY_MATRIX = {"alternatives": [], "criteria": [], "scores": []}
LAPTOPS = {
    "alternatives": [{"name": "Atlas"}, {"name": "Borea"}, {"name": "Cirrus"}],
    "criteria": [
        {"name": "Price", "direction": "min"},
        {"name": "Battery", "direction": "max"},
    ],
    "scores": [[1200.0, 10.0], [1000.0, 8.0], [800.0, 5.0]],
}
# Fails the input rules, so each access check must come before them.
BAD_WEIGHTS = {"method": "direct", "weights": {"999999": 1}}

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
    # Finishing is iterations/05 (BIMBee1) and plan step 6 (GCBIM); tests set any state directly.
    Task.objects.filter(pk=task_id).update(state=state)


def matrix_with_criteria(count: int) -> dict[str, Any]:
    """Two alternatives on `count` maximised criteria."""
    return {
        "alternatives": [{"name": "Atlas"}, {"name": "Borea"}],
        "criteria": [{"name": f"C{j}", "direction": "max"} for j in range(count)],
        "scores": [[1.0 + j for j in range(count)], [2.0] * count],
    }


def started_task(
    coordinator: Any,
    member: Any,
    matrix_body: dict[str, Any] = LAPTOPS,
    others: tuple[Any, ...] = (),
    changes: dict[str, Any] | None = None,
    **params: Any,
) -> dict[str, Any]:
    """An active task on `matrix_body` with `member` and `others` joined, with its
    alternative and criterion ids in position order. `changes` is PATCHed onto the draft."""
    task_id = create_task(coordinator, **params).json()["id"]
    client = client_for(coordinator)
    if changes:
        patched = client.patch(task_url(task_id), changes, content_type="application/json")
        assert patched.status_code == 200
    matrix = client.put(
        f"{task_url(task_id)}/matrix", matrix_body, content_type="application/json"
    ).json()
    for user in (member, *others):
        join(task_id, user)
    assert client.post(f"{task_url(task_id)}/start").status_code == 200
    return {
        "id": task_id,
        "alternatives": [item["id"] for item in matrix["alternatives"]],
        "criteria": [item["id"] for item in matrix["criteria"]],
    }


def ahp(*comparisons: tuple[int, int, float]) -> dict[str, Any]:
    return {
        "method": "ahp",
        "comparisons": [
            {"first": first, "second": second, "value": value}
            for first, second, value in comparisons
        ],
    }


def close_current_iteration(task_id: int) -> None:
    # Puts the iteration where a GCBIM iteration waits for the leader, without submitting
    # for everyone; `test_closing` covers closing by the last submission.
    Iteration.objects.filter(task_id=task_id).update(state=IterationState.CLOSED)


def post_weights(user: Any, task_id: int, action: str, body: Any):
    """POST a weights body to `preview` or `submission`."""
    return client_for(user).post(
        f"{task_url(task_id)}/{action}", body, content_type="application/json"
    )
