"""Iteration services: start and cancel a task, preview and submit weights, and close an
iteration, with BIMBee1 elimination; and the read views of the iterations.

Services raise `hive_decide.errors` classes and never know about HTTP.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.db import models, transaction
from django.db.models import Exists, F, OuterRef, QuerySet
from django.utils import timezone

from hive_decide import errors
from hive_decide.apps.decisions.models import (
    Aggregation,
    AgreementCoefficient,
    Alternative,
    Criterion,
    Direction,
    GroupMethod,
    Iteration,
    IterationState,
    Participant,
    Score,
    Submission,
    Task,
    TaskState,
)
from hive_decide.apps.decisions.services._access import (
    ITERATION_NOT_FOUND,
    TASK_NOT_ACTIVE,
    VALIDATION_ERROR,
    coordinator_task,
    draft_task_of_coordinator,
    member_task,
)
from hive_decide.apps.decisions.services.task_detail import TaskDetail, count_of, detail_for
from hive_decide.core.aggregation import (
    CopelandResult,
    borda,
    borda_ranking,
    copeland,
    copeland_ranking,
)
from hive_decide.core.agreement import agreement, average_agreement
from hive_decide.core.bimbee1 import GroupResult, eliminate
from hive_decide.core.normalization import Direction as CoreDirection
from hive_decide.core.normalization import normalize
from hive_decide.core.ranking import Ranking, ranking_from_results
from hive_decide.core.weights import (
    CR_THRESHOLD,
    MAX_AHP_CRITERIA,
    ahp_weights,
    is_consistent,
    normalize_weights,
)
from hive_decide.core.wsm import wsm

TASK_NOT_READY = "The task is not ready to start."
NOT_PARTICIPANT = "Only a participant of the task may do this."
ITERATION_NOT_OPEN = "The current iteration is not open for submissions."
ALREADY_SUBMITTED = "You have already submitted in this iteration."
CR_TOO_HIGH = f"The comparisons are too inconsistent (CR above {CR_THRESHOLD:.2f}); revise them."
AHP_TOO_MANY_CRITERIA = f"AHP allows at most {MAX_AHP_CRITERIA} criteria; use direct weights."
PAIR_UNEXPECTED = "Not a pair of this task's criteria with first before second in position order."
PAIR_REPEATED = "This pair is given more than once."
NOT_SAATY_VALUE = "Must be one of Saaty's values 1 to 9 or 1/2 to 1/9."
SAATY_VALUES = tuple(float(v) for v in range(1, 10)) + tuple(1 / v for v in range(2, 10))
# Wide enough for 1/3 typed as 0.333333, far narrower than the gap between 1/8 and 1/9.
SAATY_TOLERANCE = 1e-6
CORE_DIRECTIONS = {Direction.MAX: CoreDirection.MAXIMIZE, Direction.MIN: CoreDirection.MINIMIZE}


class WeightMethod(models.TextChoices):
    """How an ЛВР gives criterion weights: directly or by AHP pairwise comparisons."""

    DIRECT = "direct"
    AHP = "ahp"


METHOD_FIELDS = {WeightMethod.DIRECT: "weights", WeightMethod.AHP: "comparisons"}


@dataclass(frozen=True)
class Computation:
    """One ЛВР's weights and ranking; vectors keyed by id strings, ranking by id groups."""

    weights: dict[str, float]
    cr: float | None
    consistent: bool
    individual_results: dict[str, float]
    ranking: list[list[int]]

    def results(self) -> dict[str, Any]:
        """What a `Submission` stores in `results`; `consistent` follows from `cr`."""
        return {
            "weights": self.weights,
            "cr": self.cr,
            "individual_results": self.individual_results,
            "ranking": self.ranking,
        }


def _normalised_matrix(task: Task) -> dict[str, dict[str, float]]:
    """`core.normalize` over the whole matrix, keyed by alternative and criterion ids.

    JSON object keys are strings, so the ids are stored as strings.
    """
    directions = {
        str(criterion_id): CORE_DIRECTIONS[Direction(direction)]
        for criterion_id, direction in Criterion.objects.filter(task=task).values_list(
            "id", "direction"
        )
    }
    matrix: dict[str, dict[str, float]] = {}
    cells = Score.objects.filter(alternative__task=task).values_list(
        "alternative_id", "criterion_id", "value"
    )
    for alternative_id, criterion_id, value in cells:
        matrix.setdefault(str(alternative_id), {})[str(criterion_id)] = value
    return normalize(matrix, directions)


def _unmet_start_conditions(task: Task) -> dict[str, list[str]]:
    """Every reason the draft cannot start yet, as `{key: [reason]}`; empty when ready."""
    alternative_count = Alternative.objects.filter(task=task).count()
    criterion_count = Criterion.objects.filter(task=task).count()
    score_count = Score.objects.filter(alternative__task=task).count()
    participant_count = Participant.objects.filter(task=task).count()
    unmet: dict[str, str] = {}
    if alternative_count < 2:
        unmet["alternatives"] = "too_few"
    if criterion_count < 1:
        unmet["criteria"] = "too_few"
    if score_count < alternative_count * criterion_count:
        unmet["matrix"] = "incomplete"
    if participant_count < 2:
        unmet["participants"] = "too_few"
    if task.group_method == GroupMethod.BIMBEE1:
        # The `task_bimbee1_params` constraint guarantees both under BIMBee1.
        assert task.t is not None
        assert task.q is not None
        if task.t >= alternative_count:
            unmet["t"] = "not_below_alternatives"
        elif task.max_iterations < math.ceil((alternative_count - task.t) / task.q):
            unmet["max_iterations"] = "too_small"
    return {key: [reason] for key, reason in unmet.items()}


def start_task(user: AbstractBaseUser, task_id: int) -> TaskDetail:
    """Start a complete draft: store the normalised matrix and open iteration 1.

    Every unmet condition is reported at once, so the coordinator can fix them together.
    """
    with transaction.atomic():
        task = draft_task_of_coordinator(user, task_id)
        unmet = _unmet_start_conditions(task)
        if unmet:
            raise errors.Conflict("task_not_ready", TASK_NOT_READY, unmet)
        task.normalised_matrix = _normalised_matrix(task)
        task.state = TaskState.ACTIVE
        task.save(update_fields=["normalised_matrix", "state"])
        Iteration.objects.create(task=task, number=1, state=IterationState.OPEN)
    return detail_for(task, user)


def cancel_task(user: AbstractBaseUser, task_id: int) -> TaskDetail:
    """Cancel an active task; its iterations and submissions stay as history.

    A draft is deleted rather than cancelled, so only an active task qualifies.
    """
    with transaction.atomic():
        task = coordinator_task(user, task_id)
        if task.state != TaskState.ACTIVE:
            raise errors.Conflict("task_not_active", TASK_NOT_ACTIVE)
        task.state = TaskState.CANCELLED
        task.save(update_fields=["state"])
    return detail_for(task, user)


@dataclass(frozen=True)
class Participation:
    """The caller's `Participant` record in an active task, with its open iteration."""

    task: Task
    participant: Participant
    iteration: Iteration


def _participation(user: AbstractBaseUser, task_id: int, *, lock: bool = False) -> Participation:
    """Load the caller's place in an active task with an open iteration.

    Checks 404, 403 `not_participant`, 409 `task_not_active`, 409 `iteration_not_open`.
    """
    task = member_task(user, task_id, lock=lock)
    participant = Participant.objects.filter(task=task, user=user).first()
    if participant is None:
        raise errors.PermissionDenied("not_participant", NOT_PARTICIPANT)
    if task.state != TaskState.ACTIVE:
        raise errors.Conflict("task_not_active", TASK_NOT_ACTIVE)
    iterations = Iteration.objects.filter(task=task).order_by("-number")
    if lock:
        # The submission that completes the iteration closes it under this lock.
        iterations = iterations.select_for_update()
    iteration = iterations.first()
    if iteration is None or iteration.state != IterationState.OPEN:
        raise errors.Conflict("iteration_not_open", ITERATION_NOT_OPEN)
    return Participation(task=task, participant=participant, iteration=iteration)


def _invalid(paths: dict[str, list[str]]) -> errors.InvalidInput:
    return errors.InvalidInput("validation_error", VALIDATION_ERROR, paths)


def _direct_weights(criteria: list[str], raw: dict[str, float]) -> dict[str, float]:
    """`core.normalize_weights` once the keys are exactly the task's criterion ids."""
    problems = {
        f"weights.{key}": ["Not a criterion of this task."] for key in raw if key not in criteria
    }
    problems |= {
        f"weights.{key}": ["Missing weight of this criterion."]
        for key in criteria
        if key not in raw
    }
    if not problems and not any(raw.values()):
        problems["weights"] = ["The weights must not all be zero."]
    if problems:
        raise _invalid(problems)
    return normalize_weights({key: raw[key] for key in criteria})


def _saaty_value(value: float) -> float | None:
    """The Saaty scale value within `SAATY_TOLERANCE` of `value`, or `None`."""
    return next((saaty for saaty in SAATY_VALUES if abs(value - saaty) <= SAATY_TOLERANCE), None)


def _ahp_comparisons(
    criteria: list[str], comparisons: list[dict[str, Any]]
) -> dict[tuple[str, str], float]:
    """The snapped value of every pair, once each pair is given exactly once in position order.

    Every problem is reported at once, keyed by the path of the comparison at fault.
    """
    expected = {(first, second) for i, first in enumerate(criteria) for second in criteria[i + 1 :]}
    given: set[tuple[str, str]] = set()
    snapped: dict[tuple[str, str], float] = {}
    problems: dict[str, list[str]] = {}
    for index, comparison in enumerate(comparisons):
        pair = (str(comparison["first"]), str(comparison["second"]))
        if pair not in expected:
            problems[f"comparisons.{index}"] = [PAIR_UNEXPECTED]
        elif pair in given:
            problems[f"comparisons.{index}"] = [PAIR_REPEATED]
        given.add(pair)
        value = _saaty_value(comparison["value"])
        if value is None:
            problems[f"comparisons.{index}.value"] = [NOT_SAATY_VALUE]
        elif pair in expected:
            snapped.setdefault(pair, value)
    missing = sorted(
        expected - given,
        key=lambda pair: (criteria.index(pair[0]), criteria.index(pair[1])),
    )
    if missing:
        problems["comparisons"] = [
            f"Missing the comparison of {first} with {second}." for first, second in missing
        ]
    if problems:
        raise _invalid(problems)
    return snapped


def _check_method_fields(entered: dict[str, Any]) -> None:
    """The body carries the field of its method and not the other one."""
    problems: dict[str, list[str]] = {}
    for method, field in METHOD_FIELDS.items():
        if method == entered["method"] and field not in entered:
            problems[field] = [f"Required for the {method} method."]
        elif method != entered["method"] and field in entered:
            problems[field] = [f"Only for the {method} method."]
    if problems:
        raise _invalid(problems)


def _computed_weights(
    criteria: list[str], entered: dict[str, Any]
) -> tuple[dict[str, float], float | None, bool]:
    """Weights, CR (`None` for direct) and consistency from the body as sent.

    Too many criteria for AHP is reported first: no body fixes it, only direct weights.
    """
    if entered["method"] == WeightMethod.AHP and len(criteria) > MAX_AHP_CRITERIA:
        raise errors.InvalidInput("ahp_too_many_criteria", AHP_TOO_MANY_CRITERIA)
    _check_method_fields(entered)
    if entered["method"] == WeightMethod.DIRECT:
        return _direct_weights(criteria, entered["weights"]), None, True
    result = ahp_weights(criteria, _ahp_comparisons(criteria, entered["comparisons"]))
    return result.weights, result.cr, is_consistent(result)


def _active_alternative_ids(task: Task) -> list[int]:
    """Ids of the alternatives not eliminated yet, in position order."""
    return list(
        Alternative.objects.filter(task=task, eliminated_in__isnull=True)
        .order_by("position")
        .values_list("id", flat=True)
    )


def _ranking_to_json(ranking: Ranking[str], active: list[int]) -> list[list[int]]:
    """A core ranking over id strings as id groups, each group in position order."""
    position = {str(alternative_id): index for index, alternative_id in enumerate(active)}
    return [
        [int(key) for key in sorted(group, key=position.__getitem__)] for group in ranking.groups
    ]


def _ranking_from_json(groups: list[list[int]]) -> Ranking[str]:
    return Ranking(
        tuple(frozenset(str(alternative_id) for alternative_id in group) for group in groups)
    )


def _compute(task: Task, entered: dict[str, Any]) -> Computation:
    """Weights, then `core.wsm` over the active alternatives' stored normalised rows."""
    criteria = [
        str(criterion_id)
        for criterion_id in Criterion.objects.filter(task=task)
        .order_by("position")
        .values_list("id", flat=True)
    ]
    active = _active_alternative_ids(task)
    weights, cr, consistent = _computed_weights(criteria, entered)
    # Started tasks always have the matrix stored; it is read, never recomputed.
    assert task.normalised_matrix is not None
    rows = {
        str(alternative_id): task.normalised_matrix[str(alternative_id)]
        for alternative_id in active
    }
    results = wsm(rows, weights)
    return Computation(
        weights=weights,
        cr=cr,
        consistent=consistent,
        individual_results=results,
        ranking=_ranking_to_json(ranking_from_results(results), active),
    )


def preview(user: AbstractBaseUser, task_id: int, entered: dict[str, Any]) -> Computation:
    """An ЛВР's ranking from trial weights; nothing is recorded, so it is allowed after
    the caller's own submission."""
    return _compute(_participation(user, task_id).task, entered)


def submit(user: AbstractBaseUser, task_id: int, entered: dict[str, Any]) -> Submission:
    """Record an ЛВР's weights and ranking for the open iteration, once.

    The task row lock serialises submissions with each other and with cancel;
    the unique (iteration, participant) constraint is the second guard.
    """
    with transaction.atomic():
        participation = _participation(user, task_id, lock=True)
        if Submission.objects.filter(
            iteration=participation.iteration, participant=participation.participant
        ).exists():
            raise errors.Conflict("already_submitted", ALREADY_SUBMITTED)
        computation = _compute(participation.task, entered)
        if not computation.consistent:
            # Only AHP sets `consistent` to false, so `cr` is a number here.
            raise errors.InvalidInput("cr_too_high", CR_TOO_HIGH, {"cr": [computation.cr]})
        submission = Submission.objects.create(
            iteration=participation.iteration,
            participant=participation.participant,
            entered_weights=entered,
            results=computation.results(),
        )
        _close_if_complete(participation.task, participation.iteration)
    return submission


# Borda totals, or Copeland results, keyed by alternative id string: the input of `eliminate`.
type GroupResults = dict[str, float] | dict[str, CopelandResult]


def _group_outcome(task: Task, rankings: list[Ranking[str]]) -> tuple[GroupResults, Ranking[str]]:
    """Group results per alternative (Borda totals, or Copeland results) and the group ranking."""
    if task.aggregation == Aggregation.COPELAND:
        results = copeland(rankings)
        return results, copeland_ranking(results)
    totals = borda(rankings)
    return totals, borda_ranking(totals)


def _group_result_json(result: GroupResult) -> dict[str, Any]:
    """`{borda, copeland}` of one alternative; `copeland` is null under Borda."""
    if isinstance(result, CopelandResult):
        return {"borda": result.b, "copeland": result.c}
    return {"borda": result, "copeland": None}


def _boundary_json(boundary: GroupResult) -> float | dict[str, Any]:
    """b_q as stored: the Borda total, or `{c, b}` under Copeland."""
    if isinstance(boundary, CopelandResult):
        return {"c": boundary.c, "b": boundary.b}
    return boundary


def _close_if_complete(task: Task, iteration: Iteration) -> None:
    """Close the iteration once every participant has submitted: write its snapshot once.

    The group is locked at start, so submissions = participants means complete.
    Under BIMBee1 the same step eliminates and resolves the iteration (`_eliminate`).
    Runs under the task and iteration locks taken by `submit`.
    """
    submitted = dict(
        Submission.objects.filter(iteration=iteration)
        .order_by("participant_id")
        .values_list("participant_id", "results__ranking")
    )
    if len(submitted) < Participant.objects.filter(task=task).count():
        return
    active = _active_alternative_ids(task)
    rankings = {
        participant_id: _ranking_from_json(groups) for participant_id, groups in submitted.items()
    }
    group_results, group_ranking = _group_outcome(task, list(rankings.values()))
    agreements = {
        participant_id: agreement(ranking, group_ranking)
        for participant_id, ranking in rankings.items()
    }
    average = average_agreement(list(agreements.values()))
    iteration.snapshot = {
        "active_alternatives": active,
        "group_results": {str(key): _group_result_json(group_results[str(key)]) for key in active},
        "group_ranking": _ranking_to_json(group_ranking, active),
        "agreement": {
            str(participant_id): {
                "rho": measures.rho,
                "tau": measures.tau,
                "distance": measures.distance,
            }
            for participant_id, measures in agreements.items()
        },
        "average": {"rho": average.rho, "tau": average.tau},
        "elimination": None,
    }
    iteration.closed_at = timezone.now()
    if task.group_method == GroupMethod.BIMBEE1:
        iteration.snapshot["elimination"] = _eliminate(task, iteration, group_results, active)
        iteration.state = IterationState.RESOLVED
    else:
        # GCBIM waits here for the leader.
        iteration.state = IterationState.CLOSED
    iteration.save(update_fields=["snapshot", "state", "closed_at"])


def open_next_or_finish(task: Task, iteration: Iteration, *, finish: bool) -> None:
    """End a resolved iteration: finish the task, or open the next iteration.

    Shared by BIMBee1 elimination and the GCBIM leader's choice; runs under the task lock.
    """
    if finish:
        task.state = TaskState.FINISHED
        task.save(update_fields=["state"])
    else:
        Iteration.objects.create(task=task, number=iteration.number + 1)


def _eliminate(
    task: Task,
    iteration: Iteration,
    group_results: GroupResults,
    active: list[int],
) -> dict[str, Any]:
    """BIMBee1: eliminate by (2.25), then open the next iteration or finish the task.

    Returns the snapshot's `elimination`: `{boundary, eliminated}`.

    The task finishes when t alternatives remain or this was iteration H; an iteration
    that eliminates nothing still opens the next one. `eliminate` never leaves fewer than t,
    and start checks t < n, so every open iteration has more than t alternatives.
    """
    # BIMBee1 tasks always have t and q.
    assert task.t is not None
    assert task.q is not None
    elimination = eliminate(group_results, task.t, task.q)
    eliminated = [
        alternative_id for alternative_id in active if str(alternative_id) in elimination.eliminated
    ]
    Alternative.objects.filter(pk__in=eliminated).update(eliminated_in=iteration.number)
    finish = len(active) - len(eliminated) == task.t or iteration.number == task.max_iterations
    open_next_or_finish(task, iteration, finish=finish)
    return {"boundary": _boundary_json(elimination.boundary), "eliminated": eliminated}


# Read views


SUMMARY_FIELDS = (
    "number",
    "state",
    "submitted_count",
    "participant_count",
    "has_submitted",
    "closed_at",
)


def iterations_with_counts(task: Task, user: AbstractBaseUser) -> QuerySet[Iteration]:
    """The task's iterations annotated with their counts and the caller's `has_submitted`.

    One query whatever the number of iterations and participants. `has_submitted` is false
    for a caller without a `Participant`, who has no submissions.
    """
    submissions = Submission.objects.filter(iteration=OuterRef("pk"))
    return Iteration.objects.filter(task=task).annotate(
        submitted_count=count_of(submissions),
        participant_count=count_of(Participant.objects.filter(task=OuterRef("task"))),
        has_submitted=Exists(submissions.filter(participant__user=user)),
    )


def history(user: AbstractBaseUser, task_id: int) -> list[dict[str, Any]]:
    """A summary of every iteration of a task in number order, the same for every role.

    A draft has no iterations, so it gives an empty list; a cancelled task stays readable.
    """
    task = member_task(user, task_id)
    return list(iterations_with_counts(task, user).order_by("number").values(*SUMMARY_FIELDS))


class IterationRole(models.TextChoices):
    """Which view of one iteration the caller gets; each view has its own response schema."""

    PARTICIPANT = "participant"
    LEADER = "leader"
    # A code name for the BIMBee1 coordinator who is not an ЛВР, not a glossary term.
    OBSERVER = "observer"


# The snapshot key of each agreement coefficient; only the task's selected one is shown.
COEFFICIENT_KEYS = {AgreementCoefficient.SPEARMAN: "rho", AgreementCoefficient.KENDALL: "tau"}


def coefficient_key(task: Task) -> str:
    """The snapshot key of the task's selected agreement coefficient."""
    return COEFFICIENT_KEYS[AgreementCoefficient(task.agreement_coefficient)]


@dataclass(frozen=True)
class IterationView:
    """One iteration as its caller sees it; the API picks the schema from `role`."""

    role: IterationRole
    body: dict[str, Any]


def iteration_view(user: AbstractBaseUser, task_id: int, number: int) -> IterationView:
    """Iteration `number` of a task in the view of the caller's role.

    Checks 404 `task_not_found`, then 404 `iteration_not_found`. Reads only: every number
    comes from the submissions and the snapshot, nothing is recomputed.
    """
    task = member_task(user, task_id)
    iteration = (
        iterations_with_counts(task, user)
        .annotate(
            is_participant=Exists(Participant.objects.filter(task=OuterRef("task"), user=user))
        )
        .select_related("chosen_submission")
        .filter(number=number)
        .first()
    )
    if iteration is None:
        raise errors.NotFound("iteration_not_found", ITERATION_NOT_FOUND)
    role = _iteration_role(task, user, is_participant=iteration.is_participant)
    return VIEW_BUILDERS[role](task, user, iteration)


def _iteration_role(task: Task, user: AbstractBaseUser, *, is_participant: bool) -> IterationRole:
    """The GCBIM coordinator leads; a BIMBee1 coordinator who did not join observes."""
    if task.coordinator_id == user.pk:
        if task.group_method == GroupMethod.GCBIM:
            return IterationRole.LEADER
        if not is_participant:
            return IterationRole.OBSERVER
    return IterationRole.PARTICIPANT


def _common_fields(task: Task, iteration: Iteration) -> dict[str, Any]:
    """The fields of every view, read from the snapshot once the iteration has closed."""
    snapshot = iteration.snapshot
    fields = {
        "number": iteration.number,
        "state": iteration.state,
        "closed_at": iteration.closed_at,
        "submitted_count": iteration.submitted_count,
        "participant_count": iteration.participant_count,
        "chosen": _chosen(iteration),
    }
    if snapshot is None:
        # Only the last iteration can be open, and alternatives are eliminated only when an
        # iteration resolves, so the alternatives active now are those active in it.
        return fields | {
            "active_alternatives": _active_alternative_ids(task),
            "group": None,
            "elimination": None,
        }
    return fields | {
        "active_alternatives": snapshot["active_alternatives"],
        "group": {
            "results": snapshot["group_results"],
            "ranking": snapshot["group_ranking"],
            "average_coefficient": snapshot["average"][coefficient_key(task)],
        },
        "elimination": snapshot["elimination"],
    }


def _chosen(iteration: Iteration) -> dict[str, Any] | None:
    """The GCBIM leader's choice with the iteration's ranking, null before it and under BIMBee1.

    The ranking is the chosen submission's, or the snapshot's group ranking.
    """
    if iteration.chosen_source is None:
        return None
    if iteration.chosen_submission is not None:
        ranking = iteration.chosen_submission.results["ranking"]
    else:
        # A choice is made only on a closed iteration, which has its snapshot.
        assert iteration.snapshot is not None
        ranking = iteration.snapshot["group_ranking"]
    return {
        "source": iteration.chosen_source,
        "ranking": ranking,
        "decision": iteration.leader_decision,
    }


def _participant_view(task: Task, user: AbstractBaseUser, iteration: Iteration) -> IterationView:
    """The common fields and the caller's own submission and agreement, nobody else's."""
    own = Submission.objects.filter(iteration=iteration, participant__user=user).first()
    body = _common_fields(task, iteration)
    body["own_submission"] = None if own is None else _own_submission(own)
    body["own_agreement"] = None
    if own is not None and iteration.snapshot is not None:
        body["own_agreement"] = _agreement(task, iteration.snapshot, own.participant_id)
    return IterationView(role=IterationRole.PARTICIPANT, body=body)


def _agreement(task: Task, snapshot: dict[str, Any], participant_id: int) -> dict[str, float]:
    """One ЛВР's selected coefficient and distance from a closed iteration's snapshot."""
    measures = snapshot["agreement"][str(participant_id)]
    return {"coefficient": measures[coefficient_key(task)], "distance": measures["distance"]}


def _submitted_by(iteration: Iteration) -> list[dict[str, Any]]:
    """Who has submitted in the iteration, by participant id and display name; no data."""
    return list(
        Submission.objects.filter(iteration=iteration)
        .order_by("participant_id")
        .values("participant_id", name=F("participant__user__display_name"))
    )


def _leader_view(task: Task, user: AbstractBaseUser, iteration: Iteration) -> IterationView:
    """The participant view plus who has submitted and, once closed, every ЛВР's ranking and
    agreement with their submission ids, which the leader's choice needs; never weights."""
    body = _participant_view(task, user, iteration).body
    if iteration.snapshot is None:
        body["submitted_by"] = _submitted_by(iteration)
        body["submissions"] = None
    else:
        # Once closed, the submission rows already name who submitted, in the same order.
        body["submissions"] = _submissions(task, iteration)
        body["submitted_by"] = [
            {"participant_id": row["participant_id"], "name": row["name"]}
            for row in body["submissions"]
        ]
    if body["chosen"] is not None:
        body["chosen"]["submission_id"] = iteration.chosen_submission_id
    return IterationView(role=IterationRole.LEADER, body=body)


def _submissions(task: Task, iteration: Iteration) -> list[dict[str, Any]]:
    """Every ЛВР's ranking with their agreement from the snapshot of a closed iteration."""
    snapshot = iteration.snapshot
    assert snapshot is not None
    rows = (
        Submission.objects.filter(iteration=iteration)
        .order_by("participant_id")
        .values("id", "participant_id", "results", name=F("participant__user__display_name"))
    )
    return [
        {
            "submission_id": row["id"],
            "participant_id": row["participant_id"],
            "name": row["name"],
            "ranking": row["results"]["ranking"],
            **_agreement(task, snapshot, row["participant_id"]),
        }
        for row in rows
    ]


def _observer_view(task: Task, user: AbstractBaseUser, iteration: Iteration) -> IterationView:
    """The common fields and who has submitted; the observer has no submission of their own."""
    body = _common_fields(task, iteration) | {"submitted_by": _submitted_by(iteration)}
    return IterationView(role=IterationRole.OBSERVER, body=body)


def _own_submission(submission: Submission) -> dict[str, Any]:
    """The step-5 submission shape: the stored results next to the submission's own fields."""
    return {
        "id": submission.pk,
        "entered_weights": submission.entered_weights,
        "submitted_at": submission.submitted_at,
        **submission.results,
    }


# One builder per view.
VIEW_BUILDERS: dict[IterationRole, Callable[[Task, AbstractBaseUser, Iteration], IterationView]] = {
    IterationRole.PARTICIPANT: _participant_view,
    IterationRole.LEADER: _leader_view,
    IterationRole.OBSERVER: _observer_view,
}
