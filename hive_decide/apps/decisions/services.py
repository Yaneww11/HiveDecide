"""Task services: every role, state and input rule of the `decisions` app.

Services raise `hive_decide.errors` classes and never know about HTTP.
"""

import secrets
from dataclasses import dataclass
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.db import IntegrityError, models, transaction
from django.db.models import Case, Exists, OuterRef, Q, QuerySet, Value, When

from hive_decide import errors
from hive_decide.apps.decisions.models import GroupMethod, Participant, Task, TaskState

JOIN_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
JOIN_CODE_LENGTH = 8
JOIN_CODE_ATTEMPTS = 5

NAME_INVALID = "The name must not be blank."
TASK_NOT_FOUND = "No such task, or you are not a member of it."
NOT_COORDINATOR = "Only the coordinator of the task may do this."
TASK_NOT_DRAFT = "The task has started and can no longer be changed."
BIMBEE1_PARAMS_ONLY = "t and q apply only to BIMBee1 tasks."


class TaskRole(models.TextChoices):
    """The caller's role in a task; a coordinator who also joined is listed as coordinator."""

    COORDINATOR = "coordinator"
    PARTICIPANT = "participant"


@dataclass(frozen=True)
class TaskDetail:
    """One task as its caller sees it; the API picks the schema from `is_coordinator`."""

    task: Task
    is_coordinator: bool
    is_participant: bool
    matrix: dict[str, list[Any]]


def _new_join_code() -> str:
    return "".join(secrets.choice(JOIN_CODE_ALPHABET) for _ in range(JOIN_CODE_LENGTH))


def _is_join_code_clash(error: IntegrityError) -> bool:
    constraint_name = getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)
    return constraint_name == "task_join_code_unique"


def _save_with_new_join_code(task: Task) -> None:
    """Save the task with a fresh join code, retrying when the code is already taken."""
    for attempt in range(1, JOIN_CODE_ATTEMPTS + 1):
        task.join_code = _new_join_code()
        # The savepoint keeps the outer transaction usable after a clash.
        try:
            with transaction.atomic():
                task.save()
                return
        except IntegrityError as error:
            if attempt == JOIN_CODE_ATTEMPTS or not _is_join_code_clash(error):
                raise


def _clean_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise errors.InvalidInput("name_invalid", NAME_INVALID, {"name": [NAME_INVALID]})
    return name


def _empty_matrix() -> dict[str, list[Any]]:
    # Replaced by the matrix read in the matrix ticket.
    return {"alternatives": [], "criteria": [], "scores": []}


def _detail_for(task: Task, user: AbstractBaseUser) -> TaskDetail:
    return TaskDetail(
        task=task,
        is_coordinator=task.coordinator_id == user.pk,
        is_participant=Participant.objects.filter(task=task, user=user).exists(),
        matrix=_empty_matrix(),
    )


def create_task(user: AbstractBaseUser, name: str, group_method: GroupMethod) -> TaskDetail:
    """Create a draft task coordinated by `user`.

    Under GCBIM the coordinator is also a participant, because the leader always ranks.
    """
    name = _clean_name(name)
    bimbee1 = group_method == GroupMethod.BIMBEE1
    task = Task(
        coordinator=user,
        name=name,
        group_method=group_method,
        t=1 if bimbee1 else None,
        q=1 if bimbee1 else None,
    )
    with transaction.atomic():
        _save_with_new_join_code(task)
        if not bimbee1:
            Participant.objects.create(task=task, user=user)
    return _detail_for(task, user)


def _member_filter(user: AbstractBaseUser) -> Q:
    return Q(coordinator=user) | Q(
        Exists(Participant.objects.filter(task=OuterRef("pk"), user=user))
    )


def list_tasks(user: AbstractBaseUser) -> QuerySet[Task]:
    """The tasks `user` coordinates or participates in, newest first, annotated with `role`."""
    return (
        Task.objects.filter(_member_filter(user))
        .annotate(
            role=Case(
                When(coordinator=user, then=Value(TaskRole.COORDINATOR)),
                default=Value(TaskRole.PARTICIPANT),
            )
        )
        .order_by("-created_at", "-id")
    )


def _member_task(user: AbstractBaseUser, task_id: int, *, lock: bool = False) -> Task:
    """Load a task the caller is a member of; anyone else cannot learn that it exists."""
    tasks = Task.objects.filter(_member_filter(user))
    if lock:
        # Locks only the task row (`of`), not the rows of the membership subquery.
        tasks = tasks.select_for_update(of=("self",))
    task = tasks.filter(pk=task_id).first()
    if task is None:
        raise errors.NotFound("task_not_found", TASK_NOT_FOUND)
    return task


def get_task(user: AbstractBaseUser, task_id: int) -> TaskDetail:
    """One task in the caller's view."""
    return _detail_for(_member_task(user, task_id), user)


def _draft_task_of_coordinator(user: AbstractBaseUser, task_id: int) -> Task:
    """Lock a task for a draft change, checking 404, then 403, then 409.

    Call inside `transaction.atomic()`: the row lock keeps the change from
    interleaving with start, which flips the state under the same lock.
    """
    task = _member_task(user, task_id, lock=True)
    if task.coordinator_id != user.pk:
        raise errors.PermissionDenied("not_coordinator", NOT_COORDINATOR)
    if task.state != TaskState.DRAFT:
        raise errors.Conflict("task_not_draft", TASK_NOT_DRAFT)
    return task


def _apply_group_method(task: Task, changes: dict[str, Any]) -> None:
    """Set the group method with its t, q and the coordinator's participant record.

    The record and the defaults change only on an actual switch, so repeating
    the current method keeps t, q and a BIMBee1 coordinator who joined by code.
    """
    group_method = changes.get("group_method", task.group_method)
    if group_method == GroupMethod.GCBIM:
        given = [field for field in ("t", "q") if field in changes]
        if given:
            raise errors.InvalidInput(
                "bimbee1_params_only",
                BIMBEE1_PARAMS_ONLY,
                {field: [BIMBEE1_PARAMS_ONLY] for field in given},
            )
    switched = group_method != task.group_method
    task.group_method = group_method
    if group_method == GroupMethod.BIMBEE1:
        task.t = changes.get("t", 1 if switched else task.t)
        task.q = changes.get("q", 1 if switched else task.q)
        if switched:
            Participant.objects.filter(task=task, user_id=task.coordinator_id).delete()
    elif switched:
        task.t = task.q = None
        Participant.objects.get_or_create(task=task, user_id=task.coordinator_id)


def update_task(user: AbstractBaseUser, task_id: int, changes: dict[str, Any]) -> TaskDetail:
    """Apply a partial update of a draft task's parameters; `changes` holds only given fields."""
    with transaction.atomic():
        task = _draft_task_of_coordinator(user, task_id)
        if "name" in changes:
            task.name = _clean_name(changes["name"])
        for field in ("aggregation", "agreement_coefficient", "max_iterations"):
            if field in changes:
                setattr(task, field, changes[field])
        _apply_group_method(task, changes)
        task.save()
    return _detail_for(task, user)


def delete_task(user: AbstractBaseUser, task_id: int) -> None:
    """Delete a draft task; its matrix and participants go with it."""
    with transaction.atomic():
        _draft_task_of_coordinator(user, task_id).delete()
