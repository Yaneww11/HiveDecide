"""Starting and cancelling a task, and the current iteration in the task views."""

from typing import Any

import pytest

from hive_decide.apps.decisions.models import Iteration, Participant, Submission, Task, TaskState
from hive_decide.apps.decisions.tests.helpers import (
    NOT_COORDINATOR,
    TASK_NOT_ACTIVE,
    TASK_NOT_DRAFT,
    TASK_NOT_FOUND,
    client_for,
    create_task,
    join,
    make_user,
    set_state,
    task_url,
)

COMPLETE_LAPTOPS = {
    "alternatives": [{"name": "Atlas"}, {"name": "Borea"}, {"name": "Cirrus"}],
    "criteria": [
        {"name": "Price", "direction": "min"},
        {"name": "Battery", "direction": "max"},
    ],
    "scores": [[1200.0, 10.0], [1000.0, 8.0], [800.0, 5.0]],
}

# Iteration 1 of `ready_task` before anyone submits.
FIRST_ITERATION_UNTOUCHED = {
    "number": 1,
    "state": "open",
    "submitted_count": 0,
    "participant_count": 2,
    "has_submitted": False,
}


def post(user: Any, task_id: int, action: str):
    return client_for(user).post(f"{task_url(task_id)}/{action}")


def put_matrix(user: Any, task_id: int, body: Any) -> dict[str, Any]:
    response = client_for(user).put(
        f"{task_url(task_id)}/matrix", body, content_type="application/json"
    )
    assert response.status_code == 200
    return response.json()


def ready_task(coordinator: Any, member: Any, **payload: Any) -> int:
    """A GCBIM draft with a complete 3x2 matrix and two participants."""
    task_id = create_task(coordinator, **payload).json()["id"]
    put_matrix(coordinator, task_id, COMPLETE_LAPTOPS)
    join(task_id, member)
    return task_id


@pytest.mark.django_db
def test_start_activates_the_task_and_opens_iteration_one(coordinator, member) -> None:
    task_id = ready_task(coordinator, member)

    response = post(coordinator, task_id, "start")

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "active"
    assert body["join_code"]
    assert body["current_iteration"] == FIRST_ITERATION_UNTOUCHED
    assert Task.objects.get(pk=task_id).state == TaskState.ACTIVE


@pytest.mark.django_db
def test_start_stores_the_normalised_matrix_keyed_by_ids(coordinator, member) -> None:
    task_id = create_task(coordinator).json()["id"]
    matrix = put_matrix(coordinator, task_id, COMPLETE_LAPTOPS)
    join(task_id, member)
    atlas, borea, cirrus = (str(item["id"]) for item in matrix["alternatives"])
    price, battery = (str(item["id"]) for item in matrix["criteria"])

    post(coordinator, task_id, "start")

    # Price is minimised (best 800), battery maximised (best 10), formula (2.4).
    assert Task.objects.get(pk=task_id).normalised_matrix == {
        atlas: {price: pytest.approx(800 / 1200), battery: 1.0},
        borea: {price: 0.8, battery: 0.8},
        cirrus: {price: 1.0, battery: 0.5},
    }


def matrix_body(alternatives: int, criteria: int, empty_cell: bool = False) -> dict[str, Any]:
    scores: list[list[float | None]] = [
        [1.0 + i + j for j in range(criteria)] for i in range(alternatives)
    ]
    if empty_cell:
        scores[0][0] = None
    return {
        "alternatives": [{"name": f"A{i}"} for i in range(alternatives)],
        "criteria": [{"name": f"C{j}", "direction": "max"} for j in range(criteria)],
        "scores": scores,
    }


def not_ready(**errors: str) -> dict[str, Any]:
    return {
        "code": "task_not_ready",
        "detail": "The task is not ready to start.",
        "errors": {key: [value] for key, value in errors.items()},
    }


def draft(coordinator: Any, members: list[Any], matrix: dict[str, Any], **params: Any) -> int:
    task_id = create_task(coordinator, group_method=params.pop("group_method", "gcbim")).json()[
        "id"
    ]
    if params:
        response = client_for(coordinator).patch(
            task_url(task_id), params, content_type="application/json"
        )
        assert response.status_code == 200
    put_matrix(coordinator, task_id, matrix)
    for user in members:
        join(task_id, user)
    return task_id


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("matrix", "params", "expected"),
    [
        (matrix_body(1, 1), {}, {"alternatives": "too_few"}),
        (matrix_body(2, 0), {}, {"criteria": "too_few"}),
        (matrix_body(2, 2, empty_cell=True), {}, {"matrix": "incomplete"}),
        (
            matrix_body(3, 1),
            {"group_method": "bimbee1", "t": 3},
            {"t": "not_below_alternatives"},
        ),
        (
            # Eliminating 2 of 3 one at a time needs 2 iterations.
            matrix_body(3, 1),
            {"group_method": "bimbee1", "t": 1, "q": 1, "max_iterations": 1},
            {"max_iterations": "too_small"},
        ),
    ],
)
def test_start_of_an_incomplete_draft_names_the_unmet_condition(
    coordinator, member, stranger, matrix, params, expected
) -> None:
    task_id = draft(coordinator, [member, stranger], matrix, **params)

    response = post(coordinator, task_id, "start")

    assert response.status_code == 409
    assert response.json() == not_ready(**expected)
    task = client_for(coordinator).get(task_url(task_id)).json()
    assert task["state"] == "draft"
    assert task["current_iteration"] is None


@pytest.mark.django_db
def test_start_with_one_participant_gives_participants_too_few(coordinator) -> None:
    task_id = draft(coordinator, [], matrix_body(2, 1))

    response = post(coordinator, task_id, "start")

    assert response.status_code == 409
    assert response.json() == not_ready(participants="too_few")


@pytest.mark.django_db
def test_start_of_an_empty_draft_lists_every_unmet_condition(coordinator) -> None:
    task_id = draft(coordinator, [], matrix_body(0, 0))

    response = post(coordinator, task_id, "start")

    assert response.json() == not_ready(
        alternatives="too_few", criteria="too_few", participants="too_few"
    )


@pytest.mark.django_db
def test_start_of_a_bimbee1_draft_lists_matrix_and_t_together(coordinator, member) -> None:
    # t = 1 is not below n = 1, so max_iterations is not checked.
    task_id = draft(
        coordinator, [member], matrix_body(1, 2, empty_cell=True), group_method="bimbee1"
    )

    response = post(coordinator, task_id, "start")

    assert response.json() == not_ready(
        alternatives="too_few",
        matrix="incomplete",
        participants="too_few",
        t="not_below_alternatives",
    )


@pytest.mark.django_db
def test_max_iterations_is_enough_when_it_equals_the_iterations_needed(
    coordinator, member, stranger
) -> None:
    # (5 - 1) / 2 = 2 iterations eliminate four alternatives two at a time.
    task_id = draft(
        coordinator,
        [member, stranger],
        matrix_body(5, 1),
        group_method="bimbee1",
        t=1,
        q=2,
        max_iterations=2,
    )

    assert post(coordinator, task_id, "start").status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["start", "cancel"])
def test_start_or_cancel_by_a_non_member_gives_task_not_found(
    coordinator, member, stranger, action: str
) -> None:
    task_id = ready_task(coordinator, member)

    response = post(stranger, task_id, action)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["start", "cancel"])
def test_start_or_cancel_of_a_missing_task_gives_task_not_found(coordinator, action: str) -> None:
    response = post(coordinator, 999_999, action)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_start_by_a_participant_gives_not_coordinator_before_readiness(coordinator, member) -> None:
    # The draft lacks a matrix, so a coordinator would get task_not_ready.
    task_id = create_task(coordinator).json()["id"]
    join(task_id, member)

    response = post(member, task_id, "start")

    assert response.status_code == 403
    assert response.json() == NOT_COORDINATOR


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["active", "finished", "cancelled"])
def test_start_of_a_started_task_gives_task_not_draft_before_readiness(
    coordinator, state: str
) -> None:
    task_id = create_task(coordinator).json()["id"]
    set_state(task_id, state)

    response = post(coordinator, task_id, "start")

    assert response.status_code == 409
    assert response.json() == TASK_NOT_DRAFT


@pytest.mark.django_db
def test_a_second_start_gives_task_not_draft(coordinator, member) -> None:
    task_id = ready_task(coordinator, member)
    post(coordinator, task_id, "start")

    response = post(coordinator, task_id, "start")

    assert response.status_code == 409
    assert response.json() == TASK_NOT_DRAFT


@pytest.mark.django_db
def test_cancel_ends_an_active_task_and_keeps_its_iteration(coordinator, member) -> None:
    task_id = ready_task(coordinator, member)
    post(coordinator, task_id, "start")

    response = post(coordinator, task_id, "cancel")

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "cancelled"
    assert body["join_code"]
    assert body["current_iteration"] == FIRST_ITERATION_UNTOUCHED


@pytest.mark.django_db
def test_cancel_by_a_participant_gives_not_coordinator(coordinator, member) -> None:
    task_id = ready_task(coordinator, member)
    post(coordinator, task_id, "start")

    response = post(member, task_id, "cancel")

    assert response.status_code == 403
    assert response.json() == NOT_COORDINATOR


@pytest.mark.django_db
def test_cancel_by_a_participant_of_a_draft_gives_not_coordinator_before_state(
    coordinator, member
) -> None:
    task_id = ready_task(coordinator, member)

    response = post(member, task_id, "cancel")

    assert response.status_code == 403
    assert response.json() == NOT_COORDINATOR


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "finished", "cancelled"])
def test_cancel_of_a_task_that_is_not_active_gives_task_not_active(coordinator, state: str) -> None:
    task_id = create_task(coordinator).json()["id"]
    set_state(task_id, state)

    response = post(coordinator, task_id, "cancel")

    assert response.status_code == 409
    assert response.json() == TASK_NOT_ACTIVE
    assert client_for(coordinator).get(task_url(task_id)).json()["state"] == state


def submit(task_id: int, user: Any) -> None:
    # Submitting through the API is a later ticket; the record is all the view counts.
    Submission.objects.create(
        iteration=Iteration.objects.get(task_id=task_id, number=1),
        participant=Participant.objects.get(task_id=task_id, user=user),
        entered_weights={},
        results={},
    )


@pytest.mark.django_db
def test_both_views_count_submissions_and_tell_the_caller_whether_they_submitted(
    coordinator, member, stranger
) -> None:
    task_id = ready_task(coordinator, member)
    join(task_id, stranger)
    post(coordinator, task_id, "start")
    submit(task_id, member)

    coordinator_view = client_for(coordinator).get(task_url(task_id)).json()
    member_view = client_for(member).get(task_url(task_id)).json()

    assert "join_code" not in member_view
    assert member_view["current_iteration"] == {
        "number": 1,
        "state": "open",
        "submitted_count": 1,
        "participant_count": 3,
        "has_submitted": True,
    }
    assert coordinator_view["current_iteration"] == {
        **member_view["current_iteration"],
        "has_submitted": False,
    }


@pytest.mark.django_db
def test_a_bimbee1_coordinator_who_did_not_join_has_not_submitted(
    coordinator, member, stranger
) -> None:
    task_id = draft(coordinator, [member, stranger], matrix_body(3, 1), group_method="bimbee1")
    post(coordinator, task_id, "start")
    submit(task_id, member)

    view = client_for(coordinator).get(task_url(task_id)).json()

    assert view["current_iteration"]["submitted_count"] == 1
    assert view["current_iteration"]["participant_count"] == 2
    assert view["current_iteration"]["has_submitted"] is False


@pytest.mark.django_db
def test_the_view_shows_the_highest_numbered_iteration(coordinator, member) -> None:
    task_id = ready_task(coordinator, member)
    post(coordinator, task_id, "start")
    Iteration.objects.filter(task_id=task_id).update(state="resolved")
    Iteration.objects.create(task_id=task_id, number=2)

    view = client_for(member).get(task_url(task_id)).json()

    assert view["current_iteration"]["number"] == 2
    assert view["current_iteration"]["state"] == "open"


# The draft read bound in test_matrix_api plus one query for the current iteration.
ACTIVE_GET_MAX_QUERIES = 7


@pytest.mark.django_db
@pytest.mark.parametrize("participants", [2, 12])
def test_reading_an_active_task_takes_a_fixed_number_of_queries(
    coordinator, django_assert_max_num_queries, participants: int
) -> None:
    others = [make_user(f"ldm{i}@x.bg") for i in range(participants - 1)]
    task_id = draft(coordinator, others, matrix_body(3, 2))
    post(coordinator, task_id, "start")
    for user in others:
        submit(task_id, user)

    with django_assert_max_num_queries(ACTIVE_GET_MAX_QUERIES):
        response = client_for(others[0]).get(task_url(task_id))

    assert response.json()["current_iteration"]["submitted_count"] == participants - 1


@pytest.mark.django_db
def test_cancel_keeps_the_submissions_of_the_open_iteration(coordinator, member) -> None:
    task_id = ready_task(coordinator, member)
    post(coordinator, task_id, "start")
    submit(task_id, member)

    post(coordinator, task_id, "cancel")

    view = client_for(member).get(task_url(task_id)).json()
    assert view["state"] == "cancelled"
    assert view["current_iteration"]["state"] == "open"
    assert view["current_iteration"]["submitted_count"] == 1
    assert view["current_iteration"]["has_submitted"] is True
