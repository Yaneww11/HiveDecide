"""Lookups and checks shared by the task services: membership, roles, state and locking."""

from django.contrib.auth.base_user import AbstractBaseUser
from django.db.models import Exists, OuterRef, Q

from hive_decide import errors
from hive_decide.apps.decisions.models import Participant, Task, TaskState

TASK_NOT_FOUND = "No such task, or you are not a member of it."
NOT_COORDINATOR = "Only the coordinator of the task may do this."
TASK_NOT_DRAFT = "The task has started and can no longer be changed."
TASK_NOT_ACTIVE = "The task is not active."
ITERATION_NOT_FOUND = "No such iteration in this task."
VALIDATION_ERROR = "The request body or parameters are invalid."


def member_filter(user: AbstractBaseUser) -> Q:
    return Q(coordinator=user) | Q(
        Exists(Participant.objects.filter(task=OuterRef("pk"), user=user))
    )


def member_task(user: AbstractBaseUser, task_id: int, *, lock: bool = False) -> Task:
    """Load a task the caller is a member of; anyone else cannot learn that it exists."""
    tasks = Task.objects.filter(member_filter(user))
    if lock:
        # Locks only the task row (`of`), not the rows of the membership subquery.
        tasks = tasks.select_for_update(of=("self",))
    task = tasks.filter(pk=task_id).first()
    if task is None:
        raise errors.NotFound("task_not_found", TASK_NOT_FOUND)
    return task


def require_draft(task: Task) -> None:
    if task.state != TaskState.DRAFT:
        raise errors.Conflict("task_not_draft", TASK_NOT_DRAFT)


def coordinator_task(user: AbstractBaseUser, task_id: int) -> Task:
    """Lock a task the caller coordinates, checking 404, then 403.

    Call inside `transaction.atomic()`: the row lock serialises every change of the task.
    """
    task = member_task(user, task_id, lock=True)
    if task.coordinator_id != user.pk:
        raise errors.PermissionDenied("not_coordinator", NOT_COORDINATOR)
    return task


def draft_task_of_coordinator(user: AbstractBaseUser, task_id: int) -> Task:
    """Lock a task for a draft change, checking 404, then 403, then 409.

    Call inside `transaction.atomic()`: the row lock keeps the change from
    interleaving with start, which flips the state under the same lock.
    """
    task = coordinator_task(user, task_id)
    require_draft(task)
    return task
