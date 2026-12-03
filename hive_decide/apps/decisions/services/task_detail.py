"""The task as its caller sees it (`TaskDetail`), built by every service that returns a task."""

from dataclasses import dataclass
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.db.models import Exists, F, Func, OuterRef, QuerySet, Subquery

from hive_decide.apps.decisions.models import (
    Alternative,
    Criterion,
    Iteration,
    Participant,
    Score,
    Submission,
    Task,
    TaskState,
)


@dataclass(frozen=True)
class TaskDetail:
    """One task as its caller sees it; the API picks the schema from `is_coordinator`."""

    task: Task
    is_coordinator: bool
    is_participant: bool
    matrix: dict[str, list[Any]]
    current_iteration: dict[str, Any] | None


def matrix_view(
    alternatives: list[Alternative],
    criteria: list[Criterion],
    values: dict[tuple[int, int], float],
) -> dict[str, list[Any]]:
    """The API shape: items in position order and the n x k table, `None` for empty cells."""
    return {
        "alternatives": [
            {"id": alternative.pk, "name": alternative.name} for alternative in alternatives
        ],
        "criteria": [
            {"id": criterion.pk, "name": criterion.name, "direction": criterion.direction}
            for criterion in criteria
        ],
        "scores": [
            [values.get((alternative.pk, criterion.pk)) for criterion in criteria]
            for alternative in alternatives
        ],
    }


def _read_matrix(task: Task) -> dict[str, list[Any]]:
    """Load the task's matrix in three queries, whatever its size."""
    alternatives = list(Alternative.objects.filter(task=task).order_by("position"))
    criteria = list(Criterion.objects.filter(task=task).order_by("position"))
    cells = Score.objects.filter(alternative__task=task).values_list(
        "alternative_id", "criterion_id", "value"
    )
    values = {
        (alternative_id, criterion_id): value for alternative_id, criterion_id, value in cells
    }
    return matrix_view(alternatives, criteria, values)


def _count_of(queryset: QuerySet[Any]) -> Subquery:
    """A subquery counting the rows of `queryset`, to annotate without a GROUP BY join."""
    return Subquery(
        queryset.order_by().annotate(count=Func(F("pk"), function="COUNT")).values("count")
    )


def _current_iteration(task: Task, user: AbstractBaseUser) -> dict[str, Any] | None:
    """The highest-numbered iteration with its counts in one query; `None` for a draft."""
    if task.state == TaskState.DRAFT:
        return None
    submissions = Submission.objects.filter(iteration=OuterRef("pk"))
    return (
        Iteration.objects.filter(task=task)
        .annotate(
            submitted_count=_count_of(submissions),
            participant_count=_count_of(Participant.objects.filter(task=OuterRef("task"))),
            has_submitted=Exists(submissions.filter(participant__user=user)),
        )
        .order_by("-number")
        .values("number", "state", "submitted_count", "participant_count", "has_submitted")
        .first()
    )


def detail_for(task: Task, user: AbstractBaseUser) -> TaskDetail:
    return TaskDetail(
        task=task,
        is_coordinator=task.coordinator_id == user.pk,
        is_participant=Participant.objects.filter(task=task, user=user).exists(),
        matrix=_read_matrix(task),
        current_iteration=_current_iteration(task, user),
    )
