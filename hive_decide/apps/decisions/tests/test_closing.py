"""Closing an iteration on its last submission, through the HTTP client.

The snapshot is read from the model because it is what closing writes: it keeps both
coefficients, which no iteration view shows together. The views are tested in
`test_iteration_views_api.py`.
"""

from typing import Any

import pytest

from hive_decide.apps.decisions.models import Iteration, Participant
from hive_decide.apps.decisions.tests.helpers import (
    ITERATION_NOT_OPEN,
    THESIS_MATRIX,
    THESIS_WEIGHTS,
    client_for,
    direct,
    make_user,
    post_weights,
    started_task,
    task_url,
)


def thesis_task(coordinator: Any, member: Any, **params: Any) -> dict[str, Any]:
    """The thesis example started with E1 = coordinator, E2 = member, E3 = a third user."""
    third = make_user("third@x.bg")
    task = started_task(coordinator, member, THESIS_MATRIX, others=(third,), **params)
    task["experts"] = [coordinator, member, third]
    return task


def submit_all(task: dict[str, Any]) -> list[Any]:
    return [
        post_weights(expert, task["id"], "submission", direct(task, weights))
        for expert, weights in zip(task["experts"], THESIS_WEIGHTS, strict=True)
    ]


def participant_ids(task: dict[str, Any]) -> list[int]:
    """Participant ids of E1 … E3, in the order of `task["experts"]`."""
    by_user = dict(Participant.objects.filter(task_id=task["id"]).values_list("user_id", "id"))
    return [by_user[expert.pk] for expert in task["experts"]]


@pytest.mark.django_db
def test_the_last_submission_closes_the_thesis_example_under_borda(coordinator, member) -> None:
    task = thesis_task(coordinator, member)
    a1, a2, a3, a4 = task["alternatives"]

    responses = submit_all(task)

    assert [response.status_code for response in responses] == [201, 201, 201]
    e1, e2, e3 = (str(participant) for participant in participant_ids(task))
    iteration = Iteration.objects.get(task_id=task["id"])
    # Tables 2.6, 2.7 and 2.9 (Borda): E1 = E3 = (a4, a3, a2, a1), E2 = (a3, a2, a1, a4).
    assert iteration.snapshot == {
        "active_alternatives": [a1, a2, a3, a4],
        "group_results": {
            str(a1): {"borda": 1.0, "copeland": None},
            str(a2): {"borda": 4.0, "copeland": None},
            str(a3): {"borda": 7.0, "copeland": None},
            str(a4): {"borda": 6.0, "copeland": None},
        },
        "group_ranking": [[a3], [a4], [a2], [a1]],
        "agreement": {
            e1: {"rho": pytest.approx(0.8), "tau": pytest.approx(2 / 3), "distance": 1.0},
            e2: {"rho": pytest.approx(0.4), "tau": pytest.approx(1 / 3), "distance": 2.0},
            e3: {"rho": pytest.approx(0.8), "tau": pytest.approx(2 / 3), "distance": 1.0},
        },
        "average": {"rho": pytest.approx(2 / 3), "tau": pytest.approx(5 / 9)},
        "elimination": None,
    }


@pytest.mark.django_db
def test_the_last_submission_closes_the_thesis_example_under_copeland(coordinator, member) -> None:
    task = thesis_task(coordinator, member, changes={"aggregation": "copeland"})
    a1, a2, a3, a4 = task["alternatives"]

    submit_all(task)

    e1, e2, e3 = (str(participant) for participant in participant_ids(task))
    iteration = Iteration.objects.get(task_id=task["id"])
    # Section 2.7.3 and Tables 2.7, 2.9 (Copeland): C = (-3, -1, 1, 3), B from Table 2.6.
    assert iteration.snapshot == {
        "active_alternatives": [a1, a2, a3, a4],
        "group_results": {
            str(a1): {"borda": 1.0, "copeland": -3},
            str(a2): {"borda": 4.0, "copeland": -1},
            str(a3): {"borda": 7.0, "copeland": 1},
            str(a4): {"borda": 6.0, "copeland": 3},
        },
        "group_ranking": [[a4], [a3], [a2], [a1]],
        "agreement": {
            e1: {"rho": pytest.approx(1.0), "tau": pytest.approx(1.0), "distance": 0.0},
            e2: {"rho": pytest.approx(-0.2), "tau": pytest.approx(0.0), "distance": 3.0},
            e3: {"rho": pytest.approx(1.0), "tau": pytest.approx(1.0), "distance": 0.0},
        },
        "average": {"rho": pytest.approx(0.6), "tau": pytest.approx(2 / 3)},
        "elimination": None,
    }


@pytest.mark.django_db
def test_a_gcbim_iteration_stops_at_closed_and_the_task_stays_active(coordinator, member) -> None:
    task = thesis_task(coordinator, member)

    submit_all(task)

    view = client_for(member).get(task_url(task["id"])).json()
    iteration = Iteration.objects.get(task_id=task["id"])
    assert view["state"] == "active"
    assert view["current_iteration"]["number"] == 1
    assert view["current_iteration"]["state"] == "closed"
    assert view["current_iteration"]["submitted_count"] == 3
    assert iteration.closed_at is not None
    assert iteration.chosen_source is None
    assert iteration.leader_decision is None


@pytest.mark.django_db
def test_the_iteration_stays_open_until_the_last_submission(coordinator, member) -> None:
    task = thesis_task(coordinator, member)
    first, second, _ = task["experts"]

    for expert, weights in zip((first, second), THESIS_WEIGHTS, strict=False):
        post_weights(expert, task["id"], "submission", direct(task, weights))

    iteration = Iteration.objects.get(task_id=task["id"])
    assert iteration.state == "open"
    assert iteration.snapshot is None
    assert iteration.closed_at is None


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["preview", "submission"])
def test_after_closing_preview_and_submission_give_iteration_not_open(
    coordinator, member, action: str
) -> None:
    task = thesis_task(coordinator, member)
    submit_all(task)

    response = post_weights(member, task["id"], action, direct(task, THESIS_WEIGHTS[1]))

    assert response.status_code == 409
    assert response.json() == ITERATION_NOT_OPEN
