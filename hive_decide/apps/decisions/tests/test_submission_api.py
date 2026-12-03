"""Submitting weights once per iteration through the HTTP client."""

from datetime import datetime
from typing import Any

import pytest

from hive_decide.apps.decisions.models import Submission
from hive_decide.apps.decisions.tests.helpers import (
    BAD_WEIGHTS,
    ITERATION_NOT_OPEN,
    NOT_PARTICIPANT,
    TASK_NOT_ACTIVE,
    TASK_NOT_FOUND,
    ahp,
    client_for,
    close_current_iteration,
    invalid_input,
    matrix_with_criteria,
    post_weights,
    set_state,
    started_task,
    task_url,
)

ALREADY_SUBMITTED = {
    "code": "already_submitted",
    "detail": "You have already submitted in this iteration.",
    "errors": {},
}


def equal_weights(task: dict[str, Any]) -> dict[str, Any]:
    return {"method": "direct", "weights": {str(criterion): 1 for criterion in task["criteria"]}}


def submit(user: Any, task_id: int, body: Any):
    return post_weights(user, task_id, "submission", body)


@pytest.mark.django_db
def test_a_direct_submission_is_stored_and_returned(coordinator, member) -> None:
    task = started_task(coordinator, member)
    atlas, borea, cirrus = task["alternatives"]
    price, battery = task["criteria"]
    body = {"method": "direct", "weights": {str(price): 3, str(battery): 1}}

    response = submit(member, task["id"], body)

    # Normalised rows (2.4): Atlas (2/3, 1), Borea (0.8, 0.8), Cirrus (1, 0.5).
    assert response.status_code == 201
    submission = response.json()
    assert isinstance(submission.pop("id"), int)
    assert datetime.fromisoformat(submission.pop("submitted_at"))
    assert submission == {
        "iteration": 1,
        "entered_weights": body,
        "weights": {str(price): 0.75, str(battery): 0.25},
        "cr": None,
        "individual_results": {
            str(atlas): pytest.approx(0.75),
            str(borea): pytest.approx(0.8),
            str(cirrus): pytest.approx(0.875),
        },
        "ranking": [[cirrus], [borea], [atlas]],
    }


@pytest.mark.django_db
def test_a_consistent_ahp_submission_keeps_the_comparisons_as_sent(coordinator, member) -> None:
    task = started_task(coordinator, member, matrix_with_criteria(3))
    price, quality, support = task["criteria"]
    # Thesis §2.3, E1, with 1/3 sent rounded.
    body = ahp((price, quality, 2), (price, support, 0.5), (quality, support, 0.333333))

    response = submit(member, task["id"], body)

    assert response.status_code == 201
    submission = response.json()
    assert submission["entered_weights"] == body
    assert submission["cr"] == pytest.approx(0.009, abs=0.0005)
    assert submission["weights"] == pytest.approx(
        {str(price): 0.30, str(quality): 0.16, str(support): 0.54}, abs=0.005
    )


@pytest.mark.django_db
def test_inconsistent_ahp_comparisons_are_refused_with_their_cr(coordinator, member) -> None:
    task = started_task(coordinator, member, matrix_with_criteria(3))
    first, second, third = task["criteria"]
    body = ahp((first, second, 5), (first, third, 1 / 5), (second, third, 5))
    preview_cr = post_weights(member, task["id"], "preview", body).json()["cr"]

    response = submit(member, task["id"], body)

    # Intransitive by 5 each way: far above the 0.10 threshold.
    assert preview_cr > 0.10
    assert response.status_code == 422
    assert response.json() == {
        "code": "cr_too_high",
        "detail": "The comparisons are too inconsistent (CR above 0.10); revise them.",
        "errors": {"cr": [pytest.approx(preview_cr)]},
    }
    assert not Submission.objects.exists()


@pytest.mark.django_db
def test_input_errors_are_the_same_as_for_preview(coordinator, member) -> None:
    task = started_task(coordinator, member)

    response = submit(member, task["id"], BAD_WEIGHTS)

    assert response.status_code == 422
    assert response.json() == invalid_input(
        {"weights.999999": ["Not a criterion of this task."]}
        | {
            f"weights.{criterion}": ["Missing weight of this criterion."]
            for criterion in task["criteria"]
        }
    )


@pytest.mark.django_db
def test_an_ahp_value_off_the_saaty_scale_is_rejected(coordinator, member) -> None:
    task = started_task(coordinator, member)
    price, battery = task["criteria"]

    response = submit(member, task["id"], ahp((price, battery, 0.3)))

    assert response.status_code == 422
    assert response.json() == invalid_input(
        {"comparisons.0.value": ["Must be one of Saaty's values 1 to 9 or 1/2 to 1/9."]}
    )


@pytest.mark.django_db
def test_ahp_with_more_than_ten_criteria_is_refused(coordinator, member) -> None:
    task = started_task(coordinator, member, matrix_with_criteria(11))

    response = submit(member, task["id"], ahp())

    assert response.status_code == 422
    assert response.json() == {
        "code": "ahp_too_many_criteria",
        "detail": "AHP allows at most 10 criteria; use direct weights.",
        "errors": {},
    }
    assert not Submission.objects.exists()


@pytest.mark.django_db
def test_a_second_submission_gives_already_submitted_before_input_rules(
    coordinator, member
) -> None:
    task = started_task(coordinator, member)
    first = submit(member, task["id"], equal_weights(task))

    response = submit(member, task["id"], BAD_WEIGHTS)

    assert first.status_code == 201
    assert response.status_code == 409
    assert response.json() == ALREADY_SUBMITTED
    assert Submission.objects.count() == 1


@pytest.mark.django_db
def test_the_task_view_counts_the_submission(coordinator, member) -> None:
    task = started_task(coordinator, member)

    submit(member, task["id"], equal_weights(task))

    member_view = client_for(member).get(task_url(task["id"])).json()
    coordinator_view = client_for(coordinator).get(task_url(task["id"])).json()
    assert member_view["current_iteration"]["submitted_count"] == 1
    assert member_view["current_iteration"]["has_submitted"] is True
    assert coordinator_view["current_iteration"]["has_submitted"] is False


@pytest.mark.django_db
def test_each_participant_submits_once_independently(coordinator, member) -> None:
    task = started_task(coordinator, member)

    responses = [submit(user, task["id"], equal_weights(task)) for user in (member, coordinator)]

    assert [response.status_code for response in responses] == [201, 201]
    view = client_for(member).get(task_url(task["id"])).json()
    assert view["current_iteration"]["submitted_count"] == 2


@pytest.mark.django_db
def test_submission_by_a_non_member_gives_task_not_found(coordinator, member, stranger) -> None:
    task = started_task(coordinator, member)

    response = submit(stranger, task["id"], BAD_WEIGHTS)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_submission_to_a_missing_task_gives_task_not_found(member) -> None:
    response = submit(member, 999_999, BAD_WEIGHTS)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_a_bimbee1_coordinator_who_did_not_join_gives_not_participant(
    coordinator, member, stranger
) -> None:
    task = started_task(coordinator, member, others=(stranger,), group_method="bimbee1")
    # Not active and not open as well: the role is checked first.
    close_current_iteration(task["id"])
    set_state(task["id"], "cancelled")

    response = submit(coordinator, task["id"], BAD_WEIGHTS)

    assert response.status_code == 403
    assert response.json() == NOT_PARTICIPANT


@pytest.mark.django_db
def test_submission_after_cancel_gives_task_not_active(coordinator, member) -> None:
    task = started_task(coordinator, member)
    submit(member, task["id"], equal_weights(task))
    assert client_for(coordinator).post(f"{task_url(task['id'])}/cancel").status_code == 200

    # The caller has not submitted: the state alone blocks the submission.
    response = submit(coordinator, task["id"], equal_weights(task))

    assert response.status_code == 409
    assert response.json() == TASK_NOT_ACTIVE
    assert Submission.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "finished"])
def test_submission_to_a_task_that_is_not_active_gives_task_not_active(
    coordinator, member, state: str
) -> None:
    task = started_task(coordinator, member)
    submit(member, task["id"], equal_weights(task))
    close_current_iteration(task["id"])
    set_state(task["id"], state)

    # Already submitted and not open as well: the task state comes first.
    response = submit(member, task["id"], BAD_WEIGHTS)

    assert response.status_code == 409
    assert response.json() == TASK_NOT_ACTIVE


@pytest.mark.django_db
def test_submission_while_the_iteration_waits_for_the_leader_gives_iteration_not_open(
    coordinator, member
) -> None:
    task = started_task(coordinator, member)
    submit(member, task["id"], equal_weights(task))
    close_current_iteration(task["id"])

    # Already submitted as well: an iteration that is not open comes first.
    response = submit(member, task["id"], BAD_WEIGHTS)

    assert response.status_code == 409
    assert response.json() == ITERATION_NOT_OPEN


@pytest.mark.django_db
def test_a_new_iteration_takes_a_new_submission(coordinator, member) -> None:
    task = started_task(coordinator, member)
    submit(member, task["id"], equal_weights(task))
    close_current_iteration(task["id"])
    continued = client_for(coordinator).post(
        f"{task_url(task['id'])}/iterations/1/leader-choice",
        {"source": "group", "submission_id": None, "decision": "continue"},
        content_type="application/json",
    )
    assert continued.status_code == 200

    response = submit(member, task["id"], equal_weights(task))

    assert response.status_code == 201
    assert response.json()["iteration"] == 2
