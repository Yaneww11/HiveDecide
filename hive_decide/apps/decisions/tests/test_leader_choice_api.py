"""`POST /tasks/{id}/iterations/{n}/leader-choice`, through the HTTP client.

The leader's view of the submissions is plan step 7, so submission ids come from the database.
"""

from typing import Any

import pytest

from hive_decide.apps.decisions.models import Iteration
from hive_decide.apps.decisions.tests.helpers import (
    NOT_COORDINATOR,
    TASK_NOT_ACTIVE,
    TASK_NOT_FOUND,
    client_for,
    close_current_iteration,
    direct,
    invalid_input,
    make_user,
    post_weights,
    set_state,
    started_task,
    task_url,
)

GROUP_CONTINUE = {"source": "group", "submission_id": None, "decision": "continue"}
GROUP_FINISH = {"source": "group", "submission_id": None, "decision": "finish"}
BIMBEE1 = {"group_method": "bimbee1", "t": 1, "q": 1}
# Fails the input rule, so each check before it must come first.
BAD_CHOICE = {"source": "submission", "submission_id": None, "decision": "continue"}

NOT_GCBIM = {
    "code": "not_gcbim",
    "detail": "Only a GCBIM task has a leader choice.",
    "errors": {},
}
ITERATION_NOT_FOUND = {
    "code": "iteration_not_found",
    "detail": "No such iteration in this task.",
    "errors": {},
}
ITERATION_NOT_CURRENT = {
    "code": "iteration_not_current",
    "detail": "Only the current iteration can be chosen for.",
    "errors": {},
}
ITERATION_NOT_CLOSED = {
    "code": "iteration_not_closed",
    "detail": "The iteration is not waiting for the leader's choice.",
    "errors": {},
}
MAX_ITERATIONS_REACHED = {
    "code": "max_iterations_reached",
    "detail": "This is the last allowed iteration; the only choice is to finish.",
    "errors": {},
}


def bimbee1_task(coordinator: Any, member: Any) -> dict[str, Any]:
    """A started BIMBee1 task; its coordinator is not an ЛВР, so a second one joins."""
    return started_task(coordinator, member, others=(make_user("second@x.bg"),), changes=BIMBEE1)


def choose(user: Any, task_id: int, number: int, body: dict[str, Any]):
    return client_for(user).post(
        f"{task_url(task_id)}/iterations/{number}/leader-choice",
        body,
        content_type="application/json",
    )


def close_by_submitting(task: dict[str, Any], *users: Any) -> list[int]:
    """Submit equal weights for every ЛВР in `users`, closing the current iteration.

    Returns the submission ids in the order of `users`.
    """
    weights = (1.0,) * len(task["criteria"])
    ids = []
    for user in users:
        response = post_weights(user, task["id"], "submission", direct(task, weights))
        assert response.status_code == 201
        ids.append(response.json()["id"])
    return ids


@pytest.mark.django_db
def test_a_gcbim_run_continues_then_finishes(coordinator, member) -> None:
    task = started_task(coordinator, member)
    close_by_submitting(task, coordinator, member)

    continued = choose(coordinator, task["id"], 1, GROUP_CONTINUE)

    assert continued.status_code == 200
    assert continued.json()["state"] == "active"
    assert continued.json()["join_code"]
    assert continued.json()["current_iteration"] == {
        "number": 2,
        "state": "open",
        "submitted_count": 0,
        "participant_count": 2,
        "has_submitted": False,
    }
    first = Iteration.objects.get(task_id=task["id"], number=1)
    assert first.state == "resolved"
    assert first.chosen_source == "group"
    assert first.chosen_submission is None
    assert first.leader_decision == "continue"

    close_by_submitting(task, coordinator, member)
    finished = choose(coordinator, task["id"], 2, GROUP_FINISH)

    assert finished.status_code == 200
    assert finished.json()["state"] == "finished"
    assert finished.json()["current_iteration"]["number"] == 2
    assert finished.json()["current_iteration"]["state"] == "resolved"
    second = Iteration.objects.get(task_id=task["id"], number=2)
    assert second.leader_decision == "finish"
    assert Iteration.objects.filter(task_id=task["id"]).count() == 2


@pytest.mark.django_db
def test_choosing_a_submission_stores_it(coordinator, member) -> None:
    task = started_task(coordinator, member)
    _, chosen = close_by_submitting(task, coordinator, member)

    response = choose(
        coordinator,
        task["id"],
        1,
        {"source": "submission", "submission_id": chosen, "decision": "finish"},
    )

    assert response.status_code == 200
    assert response.json()["state"] == "finished"
    iteration = Iteration.objects.get(task_id=task["id"], number=1)
    assert iteration.chosen_source == "submission"
    assert iteration.chosen_submission_id == chosen
    assert iteration.leader_decision == "finish"


@pytest.mark.django_db
def test_the_choice_leaves_the_snapshot_unchanged(coordinator, member) -> None:
    task = started_task(coordinator, member)
    close_by_submitting(task, coordinator, member)
    snapshot = Iteration.objects.get(task_id=task["id"], number=1).snapshot

    choose(coordinator, task["id"], 1, GROUP_CONTINUE)

    assert Iteration.objects.get(task_id=task["id"], number=1).snapshot == snapshot


@pytest.mark.django_db
def test_at_the_last_iteration_continue_gives_max_iterations_reached(coordinator, member) -> None:
    task = started_task(coordinator, member, changes={"max_iterations": 1})
    close_by_submitting(task, coordinator, member)

    response = choose(coordinator, task["id"], 1, GROUP_CONTINUE)

    assert response.status_code == 409
    assert response.json() == MAX_ITERATIONS_REACHED
    assert Iteration.objects.get(task_id=task["id"], number=1).state == "closed"


@pytest.mark.django_db
def test_at_the_last_iteration_finish_works(coordinator, member) -> None:
    task = started_task(coordinator, member, changes={"max_iterations": 1})
    close_by_submitting(task, coordinator, member)

    response = choose(coordinator, task["id"], 1, GROUP_FINISH)

    assert response.status_code == 200
    assert response.json()["state"] == "finished"


@pytest.mark.django_db
def test_a_second_choice_on_the_same_iteration_gives_iteration_not_closed(
    coordinator, member
) -> None:
    task = started_task(coordinator, member)
    close_by_submitting(task, coordinator, member)
    assert choose(coordinator, task["id"], 1, GROUP_FINISH).status_code == 200
    # Through the API alone a finished task gives `task_not_active` first; reactivating it
    # reaches the guard that stops a resolved iteration from being chosen for again.
    set_state(task["id"], "active")

    response = choose(coordinator, task["id"], 1, GROUP_FINISH)

    assert response.status_code == 409
    assert response.json() == ITERATION_NOT_CLOSED


@pytest.mark.django_db
def test_a_repeated_continue_does_not_open_a_third_iteration(coordinator, member) -> None:
    task = started_task(coordinator, member)
    close_by_submitting(task, coordinator, member)
    choose(coordinator, task["id"], 1, GROUP_CONTINUE)

    response = choose(coordinator, task["id"], 2, GROUP_CONTINUE)

    # Iteration 2 is open: it is current but not closed.
    assert response.status_code == 409
    assert response.json() == ITERATION_NOT_CLOSED
    assert Iteration.objects.filter(task_id=task["id"]).count() == 2


@pytest.mark.django_db
def test_a_stale_iteration_number_gives_iteration_not_current(coordinator, member) -> None:
    task = started_task(coordinator, member)
    close_by_submitting(task, coordinator, member)
    choose(coordinator, task["id"], 1, GROUP_CONTINUE)
    close_by_submitting(task, coordinator, member)

    # Iteration 2 is closed and waits, but the client still shows iteration 1.
    response = choose(coordinator, task["id"], 1, BAD_CHOICE)

    assert response.status_code == 409
    assert response.json() == ITERATION_NOT_CURRENT


@pytest.mark.django_db
def test_a_bimbee1_task_gives_not_gcbim(coordinator, member) -> None:
    task = bimbee1_task(coordinator, member)
    set_state(task["id"], "cancelled")

    # Cancelled and with an open iteration: the method is checked first.
    response = choose(coordinator, task["id"], 1, BAD_CHOICE)

    assert response.status_code == 409
    assert response.json() == NOT_GCBIM


@pytest.mark.django_db
def test_a_submission_of_another_iteration_gives_validation_error(coordinator, member) -> None:
    task = started_task(coordinator, member)
    earlier, _ = close_by_submitting(task, coordinator, member)
    choose(coordinator, task["id"], 1, GROUP_CONTINUE)
    close_by_submitting(task, coordinator, member)

    response = choose(
        coordinator,
        task["id"],
        2,
        {"source": "submission", "submission_id": earlier, "decision": "finish"},
    )

    assert response.status_code == 422
    assert response.json() == invalid_input(
        {"submission_id": ["Not a submission of this iteration."]}
    )
    assert Iteration.objects.get(task_id=task["id"], number=2).state == "closed"


@pytest.mark.django_db
def test_a_submission_of_another_task_gives_validation_error(coordinator, member) -> None:
    other = started_task(coordinator, member)
    (foreign, _) = close_by_submitting(other, coordinator, member)
    task = started_task(coordinator, member)
    close_by_submitting(task, coordinator, member)

    response = choose(
        coordinator,
        task["id"],
        1,
        {"source": "submission", "submission_id": foreign, "decision": "finish"},
    )

    assert response.status_code == 422
    assert response.json() == invalid_input(
        {"submission_id": ["Not a submission of this iteration."]}
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            {"source": "submission", "submission_id": None, "decision": "finish"},
            "Required when the source is a submission.",
        ),
        (
            {"source": "submission", "decision": "finish"},
            "Required when the source is a submission.",
        ),
        (
            {"source": "group", "submission_id": "SUBMISSION", "decision": "finish"},
            "Only when the source is a submission.",
        ),
    ],
)
def test_submission_id_must_be_given_exactly_for_a_submission_source(
    coordinator, member, body: dict[str, Any], message: str
) -> None:
    task = started_task(coordinator, member)
    submission, _ = close_by_submitting(task, coordinator, member)
    if body.get("submission_id") == "SUBMISSION":
        body = {**body, "submission_id": submission}

    response = choose(coordinator, task["id"], 1, body)

    assert response.status_code == 422
    assert response.json() == invalid_input({"submission_id": [message]})


@pytest.mark.django_db
@pytest.mark.parametrize(
    "body",
    [
        {"source": "leader", "submission_id": None, "decision": "finish"},
        {"source": "group", "submission_id": None, "decision": "stop"},
        {"source": "group", "submission_id": None},
    ],
)
def test_a_malformed_body_gives_validation_error(coordinator, member, body) -> None:
    task = started_task(coordinator, member)
    close_by_submitting(task, coordinator, member)

    response = choose(coordinator, task["id"], 1, body)

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


@pytest.mark.django_db
def test_a_stranger_gets_task_not_found(coordinator, member, stranger) -> None:
    task = started_task(coordinator, member)

    response = choose(stranger, task["id"], 1, BAD_CHOICE)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_a_missing_task_gives_task_not_found(coordinator) -> None:
    response = choose(coordinator, 999999, 1, BAD_CHOICE)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_a_participant_gets_not_coordinator(coordinator, member) -> None:
    task = bimbee1_task(coordinator, member)

    # A BIMBee1 task as well: the role is checked before the method.
    response = choose(member, task["id"], 1, BAD_CHOICE)

    assert response.status_code == 403
    assert response.json() == NOT_COORDINATOR


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "finished", "cancelled"])
def test_a_task_that_is_not_active_gives_task_not_active(coordinator, member, state) -> None:
    task = started_task(coordinator, member)
    set_state(task["id"], state)

    # No iteration 99 either: the task state is checked first.
    response = choose(coordinator, task["id"], 99, BAD_CHOICE)

    assert response.status_code == 409
    assert response.json() == TASK_NOT_ACTIVE


@pytest.mark.django_db
def test_a_missing_iteration_gives_iteration_not_found(coordinator, member) -> None:
    task = started_task(coordinator, member)

    response = choose(coordinator, task["id"], 2, BAD_CHOICE)

    assert response.status_code == 404
    assert response.json() == ITERATION_NOT_FOUND


@pytest.mark.django_db
def test_an_open_iteration_gives_iteration_not_closed(coordinator, member) -> None:
    task = started_task(coordinator, member, changes={"max_iterations": 1})

    # Also at n = H with continue: the iteration state is checked first.
    response = choose(coordinator, task["id"], 1, BAD_CHOICE)

    assert response.status_code == 409
    assert response.json() == ITERATION_NOT_CLOSED


@pytest.mark.django_db
def test_max_iterations_reached_comes_before_the_input_rules(coordinator, member) -> None:
    task = started_task(coordinator, member, changes={"max_iterations": 1})
    close_current_iteration(task["id"])

    response = choose(coordinator, task["id"], 1, BAD_CHOICE)

    assert response.status_code == 409
    assert response.json() == MAX_ITERATIONS_REACHED
