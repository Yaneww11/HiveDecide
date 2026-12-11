"""BIMBee1 runs from start to `finished` through the HTTP client, eliminating on closing.

Snapshots are read from the model because these tests check what closing stores; the
iteration views that read it back are tested in `test_iteration_views_api.py`.
"""

from typing import Any

import pytest

from hive_decide.apps.decisions.models import Alternative, Iteration, IterationState
from hive_decide.apps.decisions.tests.helpers import (
    ALL_TIED,
    EQUAL,
    THESIS_WEIGHTS,
    bimbee1_task_with_experts,
    client_for,
    direct,
    post_weights,
    submit_round,
    task_url,
)


def snapshot(task: dict[str, Any], number: int) -> dict[str, Any]:
    return Iteration.objects.get(task_id=task["id"], number=number).snapshot


def view(task: dict[str, Any]) -> dict[str, Any]:
    return client_for(task["experts"][0]).get(task_url(task["id"])).json()


def eliminated_any(task: dict[str, Any]) -> bool:
    return Alternative.objects.filter(task_id=task["id"], eliminated_in__isnull=False).exists()


@pytest.mark.django_db
def test_table_2_11_runs_to_finished_eliminating_a1_a2_a3_in_turn(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    a1, a2, a3, a4 = task["alternatives"]

    # Table 2.11 (t = 1, q = 1): the weights of Table 2.3 stay the same in every iteration.
    for _ in range(3):
        submit_round(task)

    detail = view(task)
    assert detail["state"] == "finished"
    assert detail["current_iteration"]["number"] == 3
    assert detail["current_iteration"]["state"] == "resolved"
    eliminated_in = dict(
        Alternative.objects.filter(task_id=task["id"]).values_list("id", "eliminated_in")
    )
    assert eliminated_in == {a1: 1, a2: 2, a3: 3, a4: None}
    assert snapshot(task, 1)["elimination"] == {"boundary": 1.0, "eliminated": [a1]}
    assert snapshot(task, 2)["active_alternatives"] == [a2, a3, a4]
    assert snapshot(task, 2)["group_results"] == {
        str(a2): {"borda": 1.0, "copeland": None},
        str(a3): {"borda": 4.0, "copeland": None},
        str(a4): {"borda": 4.0, "copeland": None},
    }
    assert snapshot(task, 2)["elimination"] == {"boundary": 1.0, "eliminated": [a2]}
    assert snapshot(task, 3)["active_alternatives"] == [a3, a4]
    assert snapshot(task, 3)["elimination"] == {"boundary": 1.0, "eliminated": [a3]}
    for iteration in Iteration.objects.filter(task_id=task["id"]):
        assert iteration.state == IterationState.RESOLVED
        assert iteration.closed_at is not None
        assert iteration.chosen_source is None
        assert iteration.chosen_submission_id is None
        assert iteration.leader_decision is None


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["preview", "submission"])
def test_after_an_elimination_rankings_cover_only_the_active_alternatives(
    coordinator, member, action: str
) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    _, a2, a3, a4 = task["alternatives"]
    submit_round(task)

    response = post_weights(member, task["id"], action, direct(task, THESIS_WEIGHTS[0]))

    # E1 ranks (a4, a3, a2, a1) in Table 2.6; a1 went in iteration 1.
    assert set(response.json()["individual_results"]) == {str(a2), str(a3), str(a4)}
    assert response.json()["ranking"] == [[a4], [a3], [a2]]


@pytest.mark.django_db
def test_an_iteration_that_eliminates_nothing_opens_the_next_one(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member, ALL_TIED, max_iterations=2)

    submit_round(task, EQUAL)

    detail = view(task)
    assert detail["state"] == "active"
    assert detail["current_iteration"]["number"] == 2
    assert detail["current_iteration"]["state"] == "open"
    assert snapshot(task, 1)["elimination"] == {"boundary": 3.0, "eliminated": []}
    assert Iteration.objects.get(task_id=task["id"], number=1).state == IterationState.RESOLVED
    assert not eliminated_any(task)


@pytest.mark.django_db
def test_the_task_finishes_at_h_equal_to_h_max_with_more_than_t_left(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member, ALL_TIED, max_iterations=2)

    submit_round(task, EQUAL)
    submit_round(task, EQUAL)

    detail = view(task)
    assert detail["state"] == "finished"
    assert detail["current_iteration"]["number"] == 2
    assert detail["current_iteration"]["state"] == "resolved"
    assert Iteration.objects.filter(task_id=task["id"]).count() == 2
    assert not eliminated_any(task)


@pytest.mark.django_db
def test_under_copeland_the_boundary_is_stored_as_c_and_b(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member, aggregation="copeland")
    a1 = task["alternatives"][0]

    submit_round(task)

    # Section 2.7.3: C = (-3, -1, 1, 3), B = (1, 4, 7, 6); a1 is lowest.
    assert snapshot(task, 1)["elimination"] == {"boundary": {"c": -3, "b": 1.0}, "eliminated": [a1]}
    assert view(task)["current_iteration"]["number"] == 2
