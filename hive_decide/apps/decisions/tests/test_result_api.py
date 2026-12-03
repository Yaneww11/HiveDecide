"""`GET /tasks/{id}/result`, through the HTTP client.

The leader's view of the submissions is plan step 7, so submission ids come from the submit
responses.
"""

from typing import Any

import pytest

from hive_decide.apps.decisions.tests.helpers import (
    ALL_TIED,
    EQUAL,
    GROUP_CONTINUE,
    GROUP_FINISH,
    TASK_NOT_FOUND,
    bimbee1_task_with_experts,
    client_for,
    post_leader_choice,
    set_state,
    started_task,
    submit_round,
    submit_weights,
    task_url,
)

# LAPTOPS weights (price, battery): price alone ranks Cirrus, Borea, Atlas; battery alone
# ranks Atlas, Borea, Cirrus.
PRICE_ONLY = (1.0, 0.0)
BATTERY_ONLY = (0.0, 1.0)

TASK_NOT_FINISHED = {
    "code": "task_not_finished",
    "detail": "The task has not finished, so it has no final result.",
    "errors": {},
}


def get_result(user: Any, task_id: int):
    return client_for(user).get(f"{task_url(task_id)}/result")


@pytest.mark.django_db
def test_gcbim_gives_the_group_ranking_of_the_last_iteration(coordinator, member) -> None:
    task = started_task(coordinator, member)
    atlas, borea, cirrus = task["alternatives"]
    submit_weights(task, (coordinator, PRICE_ONLY), (member, PRICE_ONLY))
    post_leader_choice(coordinator, task["id"], 1, GROUP_CONTINUE)
    submit_weights(task, (coordinator, BATTERY_ONLY), (member, BATTERY_ONLY))
    post_leader_choice(coordinator, task["id"], 2, GROUP_FINISH)

    response = get_result(member, task["id"])

    assert response.status_code == 200
    assert response.json() == {
        "iteration": 2,
        "ranking": [[atlas], [borea], [cirrus]],
        "winners": [atlas],
        "source": "group",
    }


@pytest.mark.django_db
def test_gcbim_gives_the_chosen_submissions_ranking(coordinator, member) -> None:
    task = started_task(coordinator, member)
    atlas, borea, cirrus = task["alternatives"]
    # Opposite rankings tie every alternative in the group ranking.
    chosen, _ = submit_weights(task, (coordinator, PRICE_ONLY), (member, BATTERY_ONLY))
    post_leader_choice(
        coordinator,
        task["id"],
        1,
        {"source": "submission", "submission_id": chosen, "decision": "finish"},
    )

    response = get_result(member, task["id"])

    assert response.status_code == 200
    assert response.json() == {
        "iteration": 1,
        "ranking": [[cirrus], [borea], [atlas]],
        "winners": [cirrus],
        "source": "submission",
    }


@pytest.mark.django_db
def test_bimbee1_table_2_11_gives_a4_as_the_only_winner(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    a4 = task["alternatives"][3]
    # Table 2.11 (t = 1, q = 1): a1, a2, a3 go in iterations 1, 2, 3.
    for _ in range(3):
        submit_round(task)

    response = get_result(member, task["id"])

    assert response.status_code == 200
    assert response.json() == {"iteration": 3, "ranking": [[a4]], "winners": [a4], "source": None}


@pytest.mark.django_db
def test_bimbee1_stopped_at_h_lists_every_alternative_left(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member, ALL_TIED, max_iterations=2)
    alternatives = task["alternatives"]
    # Nothing is eliminated, so at h = H all three remain with t = 1.
    submit_round(task, EQUAL)
    submit_round(task, EQUAL)

    response = get_result(member, task["id"])

    assert response.status_code == 200
    assert response.json() == {
        "iteration": 2,
        "ranking": [alternatives],
        "winners": alternatives,
        "source": None,
    }


@pytest.mark.django_db
def test_a_tied_first_place_gives_several_winners(coordinator, member) -> None:
    task = started_task(coordinator, member)
    # Opposite rankings tie every alternative in the group ranking.
    submit_weights(task, (coordinator, PRICE_ONLY), (member, BATTERY_ONLY))
    post_leader_choice(coordinator, task["id"], 1, GROUP_FINISH)

    response = get_result(member, task["id"])

    assert response.status_code == 200
    assert response.json() == {
        "iteration": 1,
        "ranking": [task["alternatives"]],
        "winners": task["alternatives"],
        "source": "group",
    }


@pytest.mark.django_db
def test_every_member_of_a_bimbee1_task_reads_the_same_result(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    for _ in range(3):
        submit_round(task)

    # The coordinator here is not an ЛВР; `member` is.
    by_coordinator = get_result(coordinator, task["id"])
    by_member = get_result(member, task["id"])

    assert by_coordinator.status_code == 200
    assert by_member.status_code == 200
    assert by_coordinator.json() == by_member.json()


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "active", "cancelled"])
def test_a_task_that_is_not_finished_gives_task_not_finished(coordinator, member, state) -> None:
    task = started_task(coordinator, member)
    set_state(task["id"], state)

    response = get_result(member, task["id"])

    assert response.status_code == 409
    assert response.json() == TASK_NOT_FINISHED


@pytest.mark.django_db
def test_a_stranger_gets_task_not_found(coordinator, member, stranger) -> None:
    task = started_task(coordinator, member)

    # An active task: membership is checked before the state.
    response = get_result(stranger, task["id"])

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_a_missing_task_gives_task_not_found(coordinator) -> None:
    response = get_result(coordinator, 999999)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND
