"""Concurrent submissions through the HTTP client, each request on its own thread and connection.

Data must be committed for the other threads' connections to see it, so these tests use
`transaction=True`. A barrier releases the requests together; whatever order the database
then serialises them in, the outcome is the same, so the assertions do not depend on timing.
"""

import threading
from typing import Any

import pytest
from django.db import connection

from hive_decide.apps.decisions.models import Iteration, IterationState, Submission
from hive_decide.apps.decisions.services import iterations as iteration_services
from hive_decide.apps.decisions.tests.helpers import (
    THESIS_MATRIX,
    THESIS_WEIGHTS,
    bimbee1_task_with_experts,
    direct,
    make_user,
    post_weights,
    started_task,
)

# Long enough for a slow CI machine, short enough that a deadlock fails instead of hanging.
TIMEOUT_SECONDS = 30


def submit_together(task_id: int, entries: list[tuple[Any, dict[str, Any]]]) -> list[Any]:
    """POST every `(user, body)` submission at once; returns the responses in entry order."""
    barrier = threading.Barrier(len(entries), timeout=TIMEOUT_SECONDS)
    responses: list[Any] = [None] * len(entries)
    failures: list[BaseException] = []

    def send(index: int, user: Any, body: dict[str, Any]) -> None:
        try:
            barrier.wait()
            responses[index] = post_weights(user, task_id, "submission", body)
        except BaseException as failure:  # Re-raised on the main thread.
            failures.append(failure)
        finally:
            # Django opens one connection per thread; left open, it blocks the test teardown.
            connection.close()

    threads = [
        threading.Thread(target=send, args=(index, user, body))
        for index, (user, body) in enumerate(entries)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(TIMEOUT_SECONDS)
    assert not any(thread.is_alive() for thread in threads), "a submission did not finish"
    if failures:
        raise failures[0]
    return responses


def count_closings(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count the closings from every thread; the one-element list holds the count.

    A second close would write the same snapshot again, so the stored state cannot tell one
    close from two. The group outcome is computed only once the iteration is complete, so
    each call of it is one closing.
    """
    count = [0]
    lock = threading.Lock()
    group_outcome = iteration_services._group_outcome

    def counting(*args: Any, **kwargs: Any) -> Any:
        with lock:
            count[0] += 1
        return group_outcome(*args, **kwargs)

    monkeypatch.setattr(iteration_services, "_group_outcome", counting)
    return count


def submit_last_two_together(task: dict[str, Any]) -> list[Any]:
    """E1 submits alone, then E2 and E3 send the last two submissions at once."""
    first, second, third = task["experts"]
    response = post_weights(first, task["id"], "submission", direct(task, THESIS_WEIGHTS[0]))
    assert response.status_code == 201
    return submit_together(
        task["id"],
        [
            (second, direct(task, THESIS_WEIGHTS[1])),
            (third, direct(task, THESIS_WEIGHTS[2])),
        ],
    )


@pytest.mark.django_db(transaction=True)
def test_the_last_two_gcbim_submissions_at_once_close_the_iteration_once(
    coordinator, member, monkeypatch
) -> None:
    third = make_user("third@x.bg")
    task = started_task(coordinator, member, THESIS_MATRIX, others=(third,))
    task["experts"] = [coordinator, member, third]
    a1, a2, a3, a4 = task["alternatives"]
    closings = count_closings(monkeypatch)

    responses = submit_last_two_together(task)

    assert [response.status_code for response in responses] == [201, 201]
    assert closings == [1]
    iteration = Iteration.objects.get(task_id=task["id"])
    assert iteration.state == IterationState.CLOSED
    assert iteration.closed_at is not None
    # Every ЛВР's ranking reached the one snapshot: the group ranking of the thesis example.
    assert iteration.snapshot["group_ranking"] == [[a3], [a4], [a2], [a1]]
    assert len(iteration.snapshot["agreement"]) == 3
    assert Submission.objects.filter(iteration=iteration).count() == 3


@pytest.mark.django_db(transaction=True)
def test_the_last_two_bimbee1_submissions_at_once_open_exactly_one_next_iteration(
    coordinator, member, monkeypatch
) -> None:
    task = bimbee1_task_with_experts(coordinator, member)
    a1 = task["alternatives"][0]
    closings = count_closings(monkeypatch)

    responses = submit_last_two_together(task)

    assert [response.status_code for response in responses] == [201, 201]
    assert closings == [1]
    iterations = list(Iteration.objects.filter(task_id=task["id"]).order_by("number"))
    assert [(item.number, item.state) for item in iterations] == [
        (1, IterationState.RESOLVED),
        (2, IterationState.OPEN),
    ]
    first = iterations[0]
    assert first.closed_at is not None
    # Table 2.11, iteration 1: a1 is eliminated with b_q = 1.
    assert first.snapshot["elimination"] == {"boundary": 1.0, "eliminated": [a1]}
    assert len(first.snapshot["agreement"]) == 3


@pytest.mark.django_db(transaction=True)
def test_one_participant_submitting_twice_at_once_is_stored_once(coordinator, member) -> None:
    task = started_task(coordinator, member)
    body = direct(task, (1.0,) * len(task["criteria"]))

    responses = submit_together(task["id"], [(member, body), (member, body)])

    assert sorted(response.status_code for response in responses) == [201, 409]
    refused = next(response for response in responses if response.status_code == 409)
    assert refused.json()["code"] == "already_submitted"
    assert Submission.objects.count() == 1
