"""Result services: the GCBIM leader's choice after each closed iteration.

Services raise `hive_decide.errors` classes and never know about HTTP.
"""

from django.contrib.auth.base_user import AbstractBaseUser
from django.db import transaction

from hive_decide import errors
from hive_decide.apps.decisions.models import (
    ChosenSource,
    GroupMethod,
    Iteration,
    IterationState,
    LeaderDecision,
    Submission,
    TaskState,
)
from hive_decide.apps.decisions.services._access import (
    TASK_NOT_ACTIVE,
    VALIDATION_ERROR,
    coordinator_task,
)
from hive_decide.apps.decisions.services.iterations import open_next_or_finish
from hive_decide.apps.decisions.services.task_detail import TaskDetail, detail_for

NOT_GCBIM = "Only a GCBIM task has a leader choice."
ITERATION_NOT_FOUND = "No such iteration in this task."
ITERATION_NOT_CURRENT = "Only the current iteration can be chosen for."
ITERATION_NOT_CLOSED = "The iteration is not waiting for the leader's choice."
MAX_ITERATIONS_REACHED = "This is the last allowed iteration; the only choice is to finish."
SUBMISSION_REQUIRED = "Required when the source is a submission."
SUBMISSION_NOT_ALLOWED = "Only when the source is a submission."
SUBMISSION_NOT_IN_ITERATION = "Not a submission of this iteration."


def _chosen_submission(
    iteration: Iteration, source: ChosenSource, submission_id: int | None
) -> Submission | None:
    """The submission the leader names: given exactly for `submission`, from this iteration."""
    if source == ChosenSource.GROUP:
        if submission_id is not None:
            raise _invalid_submission(SUBMISSION_NOT_ALLOWED)
        return None
    if submission_id is None:
        raise _invalid_submission(SUBMISSION_REQUIRED)
    submission = Submission.objects.filter(iteration=iteration, pk=submission_id).first()
    if submission is None:
        raise _invalid_submission(SUBMISSION_NOT_IN_ITERATION)
    return submission


def _invalid_submission(message: str) -> errors.InvalidInput:
    return errors.InvalidInput("validation_error", VALIDATION_ERROR, {"submission_id": [message]})


def choose(
    user: AbstractBaseUser,
    task_id: int,
    number: int,
    source: ChosenSource,
    submission_id: int | None,
    decision: LeaderDecision,
) -> TaskDetail:
    """Record the leader's ranking of closed iteration `number`, then continue or finish.

    The ranking is the snapshot's group ranking or one submission's; the snapshot itself
    is not changed (ADR-0001). `continue` opens the next iteration, `finish` ends the task;
    at iteration H only `finish` is accepted.
    """
    with transaction.atomic():
        task = coordinator_task(user, task_id)

        if task.group_method != GroupMethod.GCBIM:
            raise errors.Conflict("not_gcbim", NOT_GCBIM)
        if task.state != TaskState.ACTIVE:
            raise errors.Conflict("task_not_active", TASK_NOT_ACTIVE)
        iteration = Iteration.objects.filter(task=task, number=number).first()
        if iteration is None:
            raise errors.NotFound("iteration_not_found", ITERATION_NOT_FOUND)
        if Iteration.objects.filter(task=task, number__gt=number).exists():
            raise errors.Conflict("iteration_not_current", ITERATION_NOT_CURRENT)
        if iteration.state != IterationState.CLOSED:
            raise errors.Conflict("iteration_not_closed", ITERATION_NOT_CLOSED)
        if decision == LeaderDecision.CONTINUE and number == task.max_iterations:
            raise errors.Conflict("max_iterations_reached", MAX_ITERATIONS_REACHED)

        iteration.chosen_submission = _chosen_submission(iteration, source, submission_id)
        iteration.chosen_source = source
        iteration.leader_decision = decision
        iteration.state = IterationState.RESOLVED
        iteration.save(
            update_fields=["chosen_source", "chosen_submission", "leader_decision", "state"]
        )

        open_next_or_finish(task, iteration, finish=decision == LeaderDecision.FINISH)

    return detail_for(task, user)
