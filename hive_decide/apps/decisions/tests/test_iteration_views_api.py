"""`GET /tasks/{id}/iterations`, through the HTTP client."""

from datetime import datetime
from typing import Any

import pytest

from hive_decide.apps.decisions.tests.helpers import (
    ALL_TIED,
    TASK_NOT_FOUND,
    bimbee1_task_with_experts,
    client_for,
    close_by_submitting,
    create_task,
    join,
    make_user,
    started_task,
    submit_round,
    task_url,
)


def get_history(user: Any, task_id: int):
    return client_for(user).get(f"{task_url(task_id)}/iterations")


def without_closed_at(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The history with `closed_at` checked present exactly for the closed iterations."""
    items = []
    for item in history:
        item = dict(item)
        closed_at = item.pop("closed_at")
        if item["state"] == "open":
            assert closed_at is None
        else:
            assert datetime.fromisoformat(closed_at)
        items.append(item)
    return items


@pytest.mark.django_db
def test_a_bimbee1_run_lists_every_iteration_in_number_order(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    # Table 2.11: each round eliminates one alternative and opens the next iteration.
    submit_round(task)
    submit_round(task)

    response = get_history(member, task["id"])

    assert response.status_code == 200
    assert without_closed_at(response.json()) == [
        {
            "number": 1,
            "state": "resolved",
            "submitted_count": 3,
            "participant_count": 3,
            "has_submitted": True,
        },
        {
            "number": 2,
            "state": "resolved",
            "submitted_count": 3,
            "participant_count": 3,
            "has_submitted": True,
        },
        {
            "number": 3,
            "state": "open",
            "submitted_count": 0,
            "participant_count": 3,
            "has_submitted": False,
        },
    ]


@pytest.mark.django_db
def test_a_bimbee1_coordinator_without_a_participant_has_not_submitted(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    submit_round(task)

    response = get_history(coordinator, task["id"])

    assert response.status_code == 200
    assert [item["has_submitted"] for item in response.json()] == [False, False]


@pytest.mark.django_db
def test_a_gcbim_iteration_waiting_for_the_leader_is_closed(coordinator, member) -> None:
    task = started_task(coordinator, member)
    close_by_submitting(task, coordinator, member)

    response = get_history(member, task["id"])

    assert response.status_code == 200
    assert without_closed_at(response.json()) == [
        {
            "number": 1,
            "state": "closed",
            "submitted_count": 2,
            "participant_count": 2,
            "has_submitted": True,
        }
    ]


@pytest.mark.django_db
def test_a_draft_has_no_iterations(coordinator, member) -> None:
    task_id = create_task(coordinator).json()["id"]
    join(task_id, member)

    response = get_history(member, task_id)

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.django_db
def test_a_cancelled_task_stays_readable(coordinator, member) -> None:
    task = started_task(coordinator, member)
    assert client_for(coordinator).post(f"{task_url(task['id'])}/cancel").status_code == 200

    response = get_history(member, task["id"])

    assert response.status_code == 200
    assert without_closed_at(response.json()) == [
        {
            "number": 1,
            "state": "open",
            "submitted_count": 0,
            "participant_count": 2,
            "has_submitted": False,
        }
    ]


@pytest.mark.django_db
def test_a_stranger_gets_task_not_found(coordinator, member, stranger) -> None:
    task = started_task(coordinator, member)

    response = get_history(stranger, task["id"])

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_a_missing_task_gives_task_not_found(coordinator) -> None:
    response = get_history(coordinator, 999999)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
@pytest.mark.parametrize(("experts", "rounds"), [(2, 1), (5, 3)])
def test_the_history_runs_a_fixed_number_of_queries(
    coordinator, member, django_assert_num_queries, experts, rounds
) -> None:
    others = tuple(make_user(f"expert{index}@x.bg") for index in range(experts - 1))
    # All tied: BIMBee1 eliminates nothing, so every round opens one more iteration.
    task = started_task(
        coordinator, member, ALL_TIED, others=others, changes={"group_method": "bimbee1"}
    )
    for _ in range(rounds):
        close_by_submitting(task, member, *others)
    client = client_for(member)

    with django_assert_num_queries(3):
        response = client.get(f"{task_url(task['id'])}/iterations")

    assert response.status_code == 200
    assert len(response.json()) == rounds + 1
