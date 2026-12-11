"""`GET /tasks/{id}/iterations` and `GET /tasks/{id}/iterations/{n}`, through the HTTP client."""

from datetime import datetime
from typing import Any

import pytest

from hive_decide.apps.decisions.tests.helpers import (
    ALL_TIED,
    GROUP_FINISH,
    TASK_NOT_FOUND,
    THESIS_MATRIX,
    THESIS_WEIGHTS,
    bimbee1_task_with_experts,
    client_for,
    close_by_submitting,
    create_task,
    direct,
    join,
    make_user,
    post_leader_choice,
    post_weights,
    started_task,
    submit_round,
    submit_weights,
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


# One iteration: `GET /tasks/{id}/iterations/{n}`


def get_iteration(user: Any, task_id: int, number: int):
    return client_for(user).get(f"{task_url(task_id)}/iterations/{number}")


def gcbim_thesis_task(coordinator: Any, member: Any, **changes: Any) -> dict[str, Any]:
    """The thesis example under GCBIM: E1 = coordinator (the leader), E2 = member, E3."""
    third = make_user("third@x.bg")
    task = started_task(
        coordinator, member, THESIS_MATRIX, others=(third,), changes=changes or None
    )
    task["experts"] = [coordinator, member, third]
    return task


def submit_as(task: dict[str, Any], expert: int) -> dict[str, Any]:
    """Submit E<expert + 1>'s Table 2.3 weights; the step-5 submission body as returned."""
    user = task["experts"][expert]
    response = post_weights(user, task["id"], "submission", direct(task, THESIS_WEIGHTS[expert]))
    assert response.status_code == 201
    return response.json()


def own(submission: dict[str, Any]) -> dict[str, Any]:
    """The submission body as `own_submission` shows it: the iteration number is the view's."""
    return {key: value for key, value in submission.items() if key != "iteration"}


@pytest.mark.django_db
def test_a_participant_sees_their_own_submission_in_an_open_gcbim_iteration(
    coordinator, member
) -> None:
    task = gcbim_thesis_task(coordinator, member)
    a1, a2, a3, a4 = task["alternatives"]
    submission = submit_as(task, 1)

    response = get_iteration(member, task["id"], 1)

    assert response.status_code == 200
    assert response.json() == {
        "number": 1,
        "state": "open",
        "closed_at": None,
        "active_alternatives": [a1, a2, a3, a4],
        "submitted_count": 1,
        "participant_count": 3,
        "group": None,
        "elimination": None,
        "chosen": None,
        "own_submission": own(submission),
        "own_agreement": None,
    }


def closed_view(response: Any) -> dict[str, Any]:
    """The 200 body without `closed_at`, checked to be set: the iteration has closed."""
    assert response.status_code == 200
    body = dict(response.json())
    assert datetime.fromisoformat(body.pop("closed_at"))
    return body


# Tables 2.6, 2.7 and 2.9 (Borda): E1 = E3 = (a4, a3, a2, a1), E2 = (a3, a2, a1, a4).
def thesis_borda_group(task: dict[str, Any], average_coefficient: Any) -> dict[str, Any]:
    a1, a2, a3, a4 = task["alternatives"]
    return {
        "results": {
            str(a1): {"borda": 1.0, "copeland": None},
            str(a2): {"borda": 4.0, "copeland": None},
            str(a3): {"borda": 7.0, "copeland": None},
            str(a4): {"borda": 6.0, "copeland": None},
        },
        "ranking": [[a3], [a4], [a2], [a1]],
        "average_coefficient": average_coefficient,
    }


@pytest.mark.django_db
def test_a_participant_sees_the_group_and_their_spearman_agreement_once_closed(
    coordinator, member
) -> None:
    task = gcbim_thesis_task(coordinator, member)
    submit_as(task, 0)
    submission = submit_as(task, 1)
    submit_as(task, 2)

    body = closed_view(get_iteration(member, task["id"], 1))

    assert body == {
        "number": 1,
        "state": "closed",
        "active_alternatives": task["alternatives"],
        "submitted_count": 3,
        "participant_count": 3,
        "group": thesis_borda_group(task, pytest.approx(2 / 3)),
        "elimination": None,
        "chosen": None,
        "own_submission": own(submission),
        # E2: rho = 0.4 and d = 2 against the group ranking.
        "own_agreement": {"coefficient": pytest.approx(0.4), "distance": 2.0},
    }


@pytest.mark.django_db
def test_under_kendall_only_tau_is_shown(coordinator, member) -> None:
    task = gcbim_thesis_task(coordinator, member, agreement_coefficient="kendall")
    submit_as(task, 0)
    submission = submit_as(task, 1)
    submit_as(task, 2)

    body = closed_view(get_iteration(member, task["id"], 1))

    assert body == {
        "number": 1,
        "state": "closed",
        "active_alternatives": task["alternatives"],
        "submitted_count": 3,
        "participant_count": 3,
        "group": thesis_borda_group(task, pytest.approx(5 / 9)),
        "elimination": None,
        "chosen": None,
        "own_submission": own(submission),
        "own_agreement": {"coefficient": pytest.approx(1 / 3), "distance": 2.0},
    }


@pytest.mark.django_db
def test_a_participant_sees_the_chosen_ranking_but_not_whose_it_is(coordinator, member) -> None:
    task = gcbim_thesis_task(coordinator, member)
    a1, a2, a3, a4 = task["alternatives"]
    submit_as(task, 0)
    submission = submit_as(task, 1)
    chosen = submit_as(task, 2)
    choice = {"source": "submission", "submission_id": chosen["id"], "decision": "continue"}
    assert post_leader_choice(coordinator, task["id"], 1, choice).status_code == 200

    body = closed_view(get_iteration(member, task["id"], 1))

    # E3's ranking (a4, a3, a2, a1), with no submission id and no owner.
    assert body == {
        "number": 1,
        "state": "resolved",
        "active_alternatives": task["alternatives"],
        "submitted_count": 3,
        "participant_count": 3,
        "group": thesis_borda_group(task, pytest.approx(2 / 3)),
        "elimination": None,
        "chosen": {
            "source": "submission",
            "ranking": [[a4], [a3], [a2], [a1]],
            "decision": "continue",
        },
        "own_submission": own(submission),
        "own_agreement": {"coefficient": pytest.approx(0.4), "distance": 2.0},
    }


@pytest.mark.django_db
def test_a_group_choice_shows_the_group_ranking(coordinator, member) -> None:
    task = gcbim_thesis_task(coordinator, member)
    a1, a2, a3, a4 = task["alternatives"]
    for expert in range(3):
        submit_as(task, expert)
    assert post_leader_choice(coordinator, task["id"], 1, GROUP_FINISH).status_code == 200

    body = closed_view(get_iteration(member, task["id"], 1))

    assert body["chosen"] == {
        "source": "group",
        "ranking": [[a3], [a4], [a2], [a1]],
        "decision": "finish",
    }


@pytest.mark.django_db
def test_a_bimbee1_participant_sees_the_elimination(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    a1, *_ = task["alternatives"]
    submission = submit_as(task, 0)
    submit_as(task, 1)
    submit_as(task, 2)

    body = closed_view(get_iteration(member, task["id"], 1))

    # Table 2.11 (t = 1, q = 1): a1 has the lowest Borda total and goes; E1 has rho = 0.8.
    assert body == {
        "number": 1,
        "state": "resolved",
        "active_alternatives": task["alternatives"],
        "submitted_count": 3,
        "participant_count": 3,
        "group": thesis_borda_group(task, pytest.approx(2 / 3)),
        "elimination": {"boundary": 1.0, "eliminated": [a1]},
        "chosen": None,
        "own_submission": own(submission),
        "own_agreement": {"coefficient": pytest.approx(0.8), "distance": 1.0},
    }


@pytest.mark.django_db
def test_under_copeland_the_group_and_the_boundary_carry_the_copeland_scores(
    coordinator, member
) -> None:
    task = bimbee1_task_with_experts(
        coordinator, member, aggregation="copeland", agreement_coefficient="kendall"
    )
    a1, a2, a3, a4 = task["alternatives"]
    submit_round(task)

    body = closed_view(get_iteration(member, task["id"], 1))

    # Section 2.7.3: C = (-3, -1, 1, 3), B = (1, 4, 7, 6); E1 agrees fully, average tau 2/3.
    assert body["group"] == {
        "results": {
            str(a1): {"borda": 1.0, "copeland": -3},
            str(a2): {"borda": 4.0, "copeland": -1},
            str(a3): {"borda": 7.0, "copeland": 1},
            str(a4): {"borda": 6.0, "copeland": 3},
        },
        "ranking": [[a4], [a3], [a2], [a1]],
        "average_coefficient": pytest.approx(2 / 3),
    }
    assert body["elimination"] == {"boundary": {"c": -3, "b": 1.0}, "eliminated": [a1]}
    assert body["own_agreement"] == {"coefficient": pytest.approx(1.0), "distance": 0.0}


@pytest.mark.django_db
def test_an_open_iteration_after_an_elimination_lists_the_remaining_alternatives(
    coordinator, member
) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    _, a2, a3, a4 = task["alternatives"]
    submit_round(task)

    response = get_iteration(member, task["id"], 2)

    assert response.status_code == 200
    assert response.json() == {
        "number": 2,
        "state": "open",
        "closed_at": None,
        "active_alternatives": [a2, a3, a4],
        "submitted_count": 0,
        "participant_count": 3,
        "group": None,
        "elimination": None,
        "chosen": None,
        "own_submission": None,
        "own_agreement": None,
    }


@pytest.mark.django_db
def test_an_earlier_iteration_keeps_the_alternatives_active_in_it(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    submit_round(task)
    submit_round(task)

    body = closed_view(get_iteration(member, task["id"], 1))

    assert body["active_alternatives"] == task["alternatives"]


@pytest.mark.django_db
def test_a_bimbee1_coordinator_who_joined_gets_the_participant_view(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    join(task["id"], coordinator)

    response = get_iteration(coordinator, task["id"], 1)

    assert response.status_code == 200
    assert response.json()["own_submission"] is None
    assert response.json()["own_agreement"] is None
    assert response.json()["participant_count"] == 4
    assert "submitted_by" not in response.json()


def submitter(task: dict[str, Any], expert: int) -> dict[str, Any]:
    """E<expert + 1> as `submitted_by` lists them: the participant id and the display name."""
    user = task["experts"][expert]
    participants = client_for(user).get(f"{task_url(task['id'])}/participants").json()
    (participant,) = (item for item in participants if item["user_id"] == user.pk)
    return {"participant_id": participant["id"], "name": user.display_name}


@pytest.mark.django_db
def test_a_bimbee1_coordinator_observes_who_has_submitted_to_an_open_iteration(
    coordinator, member
) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    a1, a2, a3, a4 = task["alternatives"]
    submit_as(task, 1)
    submit_as(task, 0)

    response = get_iteration(coordinator, task["id"], 1)

    assert response.status_code == 200
    assert response.json() == {
        "number": 1,
        "state": "open",
        "closed_at": None,
        "active_alternatives": [a1, a2, a3, a4],
        "submitted_count": 2,
        "participant_count": 3,
        "group": None,
        "elimination": None,
        "chosen": None,
        # In participant id order (join order), not submission order.
        "submitted_by": [submitter(task, 0), submitter(task, 1)],
    }


@pytest.mark.django_db
def test_a_bimbee1_coordinator_observes_the_group_and_the_elimination(coordinator, member) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    a1, *_ = task["alternatives"]
    submit_round(task)

    body = closed_view(get_iteration(coordinator, task["id"], 1))

    # Table 2.11 (t = 1, q = 1): a1 goes; no ЛВР's ranking, weights or distance.
    assert body == {
        "number": 1,
        "state": "resolved",
        "active_alternatives": task["alternatives"],
        "submitted_count": 3,
        "participant_count": 3,
        "group": thesis_borda_group(task, pytest.approx(2 / 3)),
        "elimination": {"boundary": 1.0, "eliminated": [a1]},
        "chosen": None,
        "submitted_by": [submitter(task, 0), submitter(task, 1), submitter(task, 2)],
    }


@pytest.mark.django_db
def test_a_cancelled_task_keeps_its_open_iteration_readable(coordinator, member) -> None:
    task = gcbim_thesis_task(coordinator, member)
    submission = submit_as(task, 1)
    assert client_for(coordinator).post(f"{task_url(task['id'])}/cancel").status_code == 200

    response = get_iteration(member, task["id"], 1)

    assert response.status_code == 200
    assert response.json()["state"] == "open"
    assert response.json()["submitted_count"] == 1
    assert response.json()["own_submission"] == own(submission)


ITERATION_NOT_FOUND = {
    "code": "iteration_not_found",
    "detail": "No such iteration in this task.",
    "errors": {},
}


@pytest.mark.django_db
def test_a_stranger_gets_task_not_found_for_an_iteration(coordinator, member, stranger) -> None:
    task = started_task(coordinator, member)

    response = get_iteration(stranger, task["id"], 1)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_a_stranger_gets_task_not_found_before_iteration_not_found(
    coordinator, member, stranger
) -> None:
    task = started_task(coordinator, member)

    response = get_iteration(stranger, task["id"], 99)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
@pytest.mark.parametrize("number", [0, 2])
def test_a_number_outside_the_run_gives_iteration_not_found(coordinator, member, number) -> None:
    task = started_task(coordinator, member)

    response = get_iteration(member, task["id"], number)

    assert response.status_code == 404
    assert response.json() == ITERATION_NOT_FOUND


@pytest.mark.django_db
@pytest.mark.parametrize("number", [0, 1])
def test_a_draft_has_no_iteration_to_read(coordinator, member, number) -> None:
    task_id = create_task(coordinator).json()["id"]
    join(task_id, member)

    response = get_iteration(member, task_id, number)

    assert response.status_code == 404
    assert response.json() == ITERATION_NOT_FOUND


@pytest.mark.django_db
@pytest.mark.parametrize("experts", [2, 5])
@pytest.mark.parametrize("state", ["open", "resolved"])
def test_one_iteration_runs_a_fixed_number_of_queries(
    coordinator, member, django_assert_num_queries, experts, state
) -> None:
    # The GCBIM coordinator is an ЛВР too.
    others = tuple(make_user(f"expert{index}@x.bg") for index in range(experts - 2))
    task = started_task(coordinator, member, others=others)
    submissions = close_by_submitting(task, coordinator, member, *others)
    choice = {"source": "submission", "submission_id": submissions[-1], "decision": "continue"}
    assert post_leader_choice(coordinator, task["id"], 1, choice).status_code == 200
    number = 2 if state == "open" else 1
    if state == "open":
        submit_weights(task, (member, (1.0, 1.0)))
    client = client_for(member)

    # User, task, iteration with its counts and choice, own submission; open: alternatives.
    with django_assert_num_queries(5 if state == "open" else 4):
        response = client.get(f"{task_url(task['id'])}/iterations/{number}")

    assert response.status_code == 200
    assert response.json()["state"] == state
    assert response.json()["participant_count"] == experts


# The GCBIM leader's view


def participant_ids(task: dict[str, Any]) -> dict[str, int]:
    """Each ЛВР's participant id by display name, as the participants route lists them."""
    response = client_for(task["experts"][0]).get(f"{task_url(task['id'])}/participants")
    assert response.status_code == 200
    return {item["display_name"]: item["id"] for item in response.json()}


@pytest.mark.django_db
def test_the_leader_sees_only_who_has_submitted_while_open(coordinator, member) -> None:
    task = gcbim_thesis_task(coordinator, member)
    a1, a2, a3, a4 = task["alternatives"]
    submit_as(task, 1)
    ids = participant_ids(task)

    response = get_iteration(coordinator, task["id"], 1)

    assert response.status_code == 200
    assert response.json() == {
        "number": 1,
        "state": "open",
        "closed_at": None,
        "active_alternatives": [a1, a2, a3, a4],
        "submitted_count": 1,
        "participant_count": 3,
        "group": None,
        "elimination": None,
        "chosen": None,
        "own_submission": None,
        "own_agreement": None,
        "submitted_by": [{"participant_id": ids["member"], "name": "member"}],
        "submissions": None,
    }


def leader_submissions(
    task: dict[str, Any], ids: list[int], coefficients: tuple[Any, ...]
) -> list[dict[str, Any]]:
    """The thesis submissions as the leader sees them: E1 = E3 = (a4, a3, a2, a1) at distance
    1 and E2 = (a3, a2, a1, a4) at distance 2 from the group ranking (a3, a4, a2, a1)."""
    a1, a2, a3, a4 = task["alternatives"]
    by_name = participant_ids(task)
    rankings = ([[a4], [a3], [a2], [a1]], [[a3], [a2], [a1], [a4]], [[a4], [a3], [a2], [a1]])
    return [
        {
            "submission_id": submission_id,
            "participant_id": by_name[name],
            "name": name,
            "ranking": ranking,
            "coefficient": coefficient,
            "distance": distance,
        }
        for submission_id, name, ranking, coefficient, distance in zip(
            ids,
            ("coordinator", "member", "third"),
            rankings,
            coefficients,
            (1.0, 2.0, 1.0),
            strict=True,
        )
    ]


@pytest.mark.django_db
def test_the_leader_sees_every_ranking_and_agreement_once_closed(coordinator, member) -> None:
    task = gcbim_thesis_task(coordinator, member)
    submissions = [submit_as(task, expert) for expert in range(3)]
    ids = participant_ids(task)

    body = closed_view(get_iteration(coordinator, task["id"], 1))

    assert body == {
        "number": 1,
        "state": "closed",
        "active_alternatives": task["alternatives"],
        "submitted_count": 3,
        "participant_count": 3,
        "group": thesis_borda_group(task, pytest.approx(2 / 3)),
        "elimination": None,
        "chosen": None,
        "own_submission": own(submissions[0]),
        "own_agreement": {"coefficient": pytest.approx(0.8), "distance": 1.0},
        "submitted_by": [
            {"participant_id": ids[name], "name": name}
            for name in ("coordinator", "member", "third")
        ],
        # rho: E1 = E3 = 0.8, E2 = 0.4; rankings and agreement only, no weights.
        "submissions": leader_submissions(
            task,
            [submission["id"] for submission in submissions],
            (pytest.approx(0.8), pytest.approx(0.4), pytest.approx(0.8)),
        ),
    }


@pytest.mark.django_db
def test_under_kendall_the_leader_sees_only_tau(coordinator, member) -> None:
    task = gcbim_thesis_task(coordinator, member, agreement_coefficient="kendall")
    submissions = [submit_as(task, expert) for expert in range(3)]

    body = closed_view(get_iteration(coordinator, task["id"], 1))

    # tau: E1 = E3 = 2/3 (one discordant pair of six), E2 = 1/3.
    assert body["submissions"] == leader_submissions(
        task,
        [submission["id"] for submission in submissions],
        (pytest.approx(2 / 3), pytest.approx(1 / 3), pytest.approx(2 / 3)),
    )


@pytest.mark.django_db
def test_a_submission_id_from_the_leader_view_can_be_chosen(coordinator, member) -> None:
    task = gcbim_thesis_task(coordinator, member)
    a1, a2, a3, a4 = task["alternatives"]
    for expert in range(3):
        submit_as(task, expert)
    view = get_iteration(coordinator, task["id"], 1).json()
    e2 = next(item for item in view["submissions"] if item["name"] == "member")
    choice = {"source": "submission", "submission_id": e2["submission_id"], "decision": "finish"}

    assert post_leader_choice(coordinator, task["id"], 1, choice).status_code == 200

    body = closed_view(get_iteration(coordinator, task["id"], 1))
    assert body["state"] == "resolved"
    assert body["chosen"] == {
        "source": "submission",
        "ranking": [[a3], [a2], [a1], [a4]],
        "decision": "finish",
        "submission_id": e2["submission_id"],
    }


@pytest.mark.django_db
def test_a_group_choice_has_no_submission_id_for_the_leader(coordinator, member) -> None:
    task = gcbim_thesis_task(coordinator, member)
    a1, a2, a3, a4 = task["alternatives"]
    for expert in range(3):
        submit_as(task, expert)
    assert post_leader_choice(coordinator, task["id"], 1, GROUP_FINISH).status_code == 200

    body = closed_view(get_iteration(coordinator, task["id"], 1))

    assert body["state"] == "resolved"
    assert body["chosen"] == {
        "source": "group",
        "ranking": [[a3], [a4], [a2], [a1]],
        "decision": "finish",
        "submission_id": None,
    }
    assert len(body["submissions"]) == 3


@pytest.mark.django_db
@pytest.mark.parametrize("experts", [2, 5])
@pytest.mark.parametrize("state", ["open", "closed", "resolved"])
def test_the_leader_view_runs_a_fixed_number_of_queries(
    coordinator, member, django_assert_num_queries, experts, state
) -> None:
    others = tuple(make_user(f"expert{index}@x.bg") for index in range(experts - 2))
    task = started_task(coordinator, member, others=others)
    submissions = close_by_submitting(task, coordinator, member, *others)
    if state != "closed":
        choice = {"source": "submission", "submission_id": submissions[-1], "decision": "continue"}
        assert post_leader_choice(coordinator, task["id"], 1, choice).status_code == 200
    number = 2 if state == "open" else 1
    submitted = (member, *others) if state == "open" else (coordinator, member, *others)
    if state == "open":
        submit_weights(task, *((user, (1.0, 1.0)) for user in submitted))
    client = client_for(coordinator)

    # The participant view's queries (open: 5, closed and resolved: 4), then one more.
    # Open: who has submitted. Closed and resolved: every submission, whose rows also
    # give who has submitted.
    with django_assert_num_queries(6 if state == "open" else 5):
        response = client.get(f"{task_url(task['id'])}/iterations/{number}")

    assert response.status_code == 200
    assert response.json()["state"] == state
    assert len(response.json()["submitted_by"]) == len(submitted)


@pytest.mark.django_db
@pytest.mark.parametrize("experts", [3, 6])
@pytest.mark.parametrize("state", ["open", "resolved"])
def test_the_observer_view_runs_a_fixed_number_of_queries(
    coordinator, member, django_assert_num_queries, experts, state
) -> None:
    others = tuple(make_user(f"expert{index}@x.bg") for index in range(experts - 1))
    # All tied: BIMBee1 eliminates nothing and opens iteration 2.
    task = started_task(
        coordinator, member, ALL_TIED, others=others, changes={"group_method": "bimbee1"}
    )
    close_by_submitting(task, member, *others)
    number = 2 if state == "open" else 1
    if state == "open":
        submit_weights(task, *((user, (1.0,)) for user in (member, *others[:-1])))
    client = client_for(coordinator)

    # User, task, iteration with its counts and choice, who submitted; open: alternatives.
    with django_assert_num_queries(5 if state == "open" else 4):
        response = client.get(f"{task_url(task['id'])}/iterations/{number}")

    assert response.status_code == 200
    assert response.json()["state"] == state
    assert len(response.json()["submitted_by"]) == experts - (state == "open")
