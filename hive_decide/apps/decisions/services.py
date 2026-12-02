"""Task services: every role, state and input rule of the `decisions` app.

Services raise `hive_decide.errors` classes and never know about HTTP.
"""

import math
import secrets
from collections import Counter
from dataclasses import dataclass
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.db import IntegrityError, models, transaction
from django.db.models import (
    Case,
    Exists,
    F,
    Func,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Value,
    When,
)
from django.utils import timezone

from hive_decide import errors
from hive_decide.apps.decisions.models import (
    Aggregation,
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

JOIN_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
JOIN_CODE_LENGTH = 8
JOIN_CODE_ATTEMPTS = 5

NAME_INVALID = "The name must not be blank."
TASK_NOT_FOUND = "No such task, or you are not a member of it."
NOT_COORDINATOR = "Only the coordinator of the task may do this."
TASK_NOT_DRAFT = "The task has started and can no longer be changed."
BIMBEE1_PARAMS_ONLY = "t and q apply only to BIMBee1 tasks."
MAX_MATRIX_SIZE = 20
MATRIX_TOO_LARGE = (
    f"A matrix may have at most {MAX_MATRIX_SIZE} alternatives and {MAX_MATRIX_SIZE} criteria."
)
MATRIX_SHAPE_INVALID = (
    "scores needs one row per alternative and one value per criterion in each row."
)
NAME_DUPLICATE = "Alternative names, and criterion names, must be unique ignoring case."
JOIN_CODE_INVALID = "No task has this join code."
PARTICIPANT_NOT_FOUND = "This task has no such participant."
TASK_NOT_READY = "The task is not ready to start."
TASK_NOT_ACTIVE = "The task is not active."
NOT_PARTICIPANT = "Only a participant of the task may do this."
ITERATION_NOT_OPEN = "The current iteration is not open for submissions."
ALREADY_SUBMITTED = "You have already submitted in this iteration."
CR_TOO_HIGH = f"The comparisons are too inconsistent (CR above {CR_THRESHOLD:.2f}); revise them."
VALIDATION_ERROR = "The request body or parameters are invalid."
AHP_TOO_MANY_CRITERIA = f"AHP allows at most {MAX_AHP_CRITERIA} criteria; use direct weights."
PAIR_UNEXPECTED = "Not a pair of this task's criteria with first before second in position order."
PAIR_REPEATED = "This pair is given more than once."
NOT_SAATY_VALUE = "Must be one of Saaty's values 1 to 9 or 1/2 to 1/9."
SAATY_VALUES = tuple(float(v) for v in range(1, 10)) + tuple(1 / v for v in range(2, 10))
# Wide enough for 1/3 typed as 0.333333, far narrower than the gap between 1/8 and 1/9.
SAATY_TOLERANCE = 1e-6
LEADER_MUST_PARTICIPATE = (
    "The coordinator of a GCBIM task is its leader and must stay a participant."
)
CORE_DIRECTIONS = {Direction.MAX: CoreDirection.MAXIMIZE, Direction.MIN: CoreDirection.MINIMIZE}


class TaskRole(models.TextChoices):
    """The caller's role in a task; a coordinator who also joined is listed as coordinator."""

    COORDINATOR = "coordinator"
    PARTICIPANT = "participant"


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


@dataclass(frozen=True)
class TaskDetail:
    """One task as its caller sees it; the API picks the schema from `is_coordinator`."""

    task: Task
    is_coordinator: bool
    is_participant: bool
    matrix: dict[str, list[Any]]
    current_iteration: dict[str, Any] | None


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


def _matrix_view(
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
    return _matrix_view(alternatives, criteria, values)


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


def _detail_for(task: Task, user: AbstractBaseUser) -> TaskDetail:
    return TaskDetail(
        task=task,
        is_coordinator=task.coordinator_id == user.pk,
        is_participant=Participant.objects.filter(task=task, user=user).exists(),
        matrix=_read_matrix(task),
        current_iteration=_current_iteration(task, user),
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


def _require_draft(task: Task) -> None:
    if task.state != TaskState.DRAFT:
        raise errors.Conflict("task_not_draft", TASK_NOT_DRAFT)


def _coordinator_task(user: AbstractBaseUser, task_id: int) -> Task:
    """Lock a task the caller coordinates, checking 404, then 403.

    Call inside `transaction.atomic()`: the row lock serialises every change of the task.
    """
    task = _member_task(user, task_id, lock=True)
    if task.coordinator_id != user.pk:
        raise errors.PermissionDenied("not_coordinator", NOT_COORDINATOR)
    return task


def _draft_task_of_coordinator(user: AbstractBaseUser, task_id: int) -> Task:
    """Lock a task for a draft change, checking 404, then 403, then 409.

    Call inside `transaction.atomic()`: the row lock keeps the change from
    interleaving with start, which flips the state under the same lock.
    """
    task = _coordinator_task(user, task_id)
    _require_draft(task)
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


def _duplicate_name_paths(field: str, names: list[str]) -> list[str]:
    """The path of every name that appears more than once in `names`, ignoring case."""
    counts = Counter(name.casefold() for name in names)
    return [f"{field}.{i}.name" for i, name in enumerate(names) if counts[name.casefold()] > 1]


def _reject_paths(code: str, message: str, paths: list[str]) -> None:
    """Refuse the matrix with `message` on every path, when there are any."""
    if paths:
        raise errors.InvalidInput(code, message, {path: [message] for path in paths})


def _check_matrix(
    alternatives: list[str],
    criteria: list[tuple[str, Direction]],
    scores: list[list[float | None]],
) -> None:
    too_large = [
        field
        for field, items in (("alternatives", alternatives), ("criteria", criteria))
        if len(items) > MAX_MATRIX_SIZE
    ]
    _reject_paths("matrix_too_large", MATRIX_TOO_LARGE, too_large)
    if len(scores) != len(alternatives):
        bad_shape = ["scores"]
    else:
        bad_shape = [f"scores.{i}" for i, row in enumerate(scores) if len(row) != len(criteria)]
    _reject_paths("matrix_shape_invalid", MATRIX_SHAPE_INVALID, bad_shape)
    duplicates = _duplicate_name_paths("alternatives", alternatives) + _duplicate_name_paths(
        "criteria", [name for name, _ in criteria]
    )
    _reject_paths("name_duplicate", NAME_DUPLICATE, duplicates)


def replace_matrix(
    user: AbstractBaseUser,
    task_id: int,
    alternatives: list[str],
    criteria: list[tuple[str, Direction]],
    scores: list[list[float | None]],
) -> dict[str, list[Any]]:
    """Replace a draft task's whole matrix; `scores[i][j]` is alternative i on criterion j.

    Old rows are deleted and new ones bulk-created, so ids change on every save
    and the query count does not depend on the matrix size.
    """
    with transaction.atomic():
        task = _draft_task_of_coordinator(user, task_id)
        _check_matrix(alternatives, criteria, scores)
        Alternative.objects.filter(task=task).delete()
        Criterion.objects.filter(task=task).delete()
        new_alternatives = Alternative.objects.bulk_create(
            Alternative(task=task, name=name, position=position)
            for position, name in enumerate(alternatives)
        )
        new_criteria = Criterion.objects.bulk_create(
            Criterion(task=task, name=name, direction=direction, position=position)
            for position, (name, direction) in enumerate(criteria)
        )
        new_scores = Score.objects.bulk_create(
            Score(alternative=alternative, criterion=criterion, value=value)
            for alternative, row in zip(new_alternatives, scores, strict=True)
            for criterion, value in zip(new_criteria, row, strict=True)
            if value is not None
        )
    values = {(score.alternative_id, score.criterion_id): score.value for score in new_scores}
    return _matrix_view(new_alternatives, new_criteria, values)


def _normalise_join_code(code: str) -> str:
    """Accept the code as people type it: any case, with spaces or dashes between groups."""
    return code.upper().replace(" ", "").replace("-", "")


def join_task(user: AbstractBaseUser, code: str) -> TaskDetail:
    """Make `user` a participant of the draft task with this join code.

    Joining again changes nothing. A BIMBee1 coordinator joins this way to rank as
    an ЛВР too; a GCBIM coordinator already has a record from creation.
    """
    with transaction.atomic():
        # Locked like `_draft_task_of_coordinator`, so a join cannot interleave with start.
        task = Task.objects.select_for_update().filter(join_code=_normalise_join_code(code)).first()
        if task is None:
            raise errors.NotFound("join_code_invalid", JOIN_CODE_INVALID)
        _require_draft(task)
        Participant.objects.get_or_create(task=task, user=user)
    return _detail_for(task, user)


def list_participants(user: AbstractBaseUser, task_id: int) -> QuerySet[Participant]:
    """The task's participants in joining order, each annotated with `display_name`."""
    task = _member_task(user, task_id)
    return (
        Participant.objects.filter(task=task)
        .annotate(display_name=F("user__display_name"))
        .order_by("joined_at", "id")
    )


def remove_participant(user: AbstractBaseUser, task_id: int, participant_id: int) -> None:
    """Remove a participant from a draft: the coordinator removes anyone, an ЛВР only themselves.

    The participant is looked up before the role check; every member can list
    participant ids, so this order reveals nothing.
    """
    with transaction.atomic():
        task = _member_task(user, task_id, lock=True)
        participant = Participant.objects.filter(task=task, pk=participant_id).first()
        if participant is None:
            raise errors.NotFound("participant_not_found", PARTICIPANT_NOT_FOUND)
        if user.pk not in (task.coordinator_id, participant.user_id):
            raise errors.PermissionDenied("not_coordinator", NOT_COORDINATOR)
        _require_draft(task)
        if task.group_method == GroupMethod.GCBIM and participant.user_id == task.coordinator_id:
            raise errors.Conflict("leader_must_participate", LEADER_MUST_PARTICIPATE)
        participant.delete()


def replace_join_code(user: AbstractBaseUser, task_id: int) -> str:
    """Give a draft task a new join code; the old one stops working at once."""
    with transaction.atomic():
        task = _draft_task_of_coordinator(user, task_id)
        _save_with_new_join_code(task)
    return task.join_code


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
        task = _draft_task_of_coordinator(user, task_id)
        unmet = _unmet_start_conditions(task)
        if unmet:
            raise errors.Conflict("task_not_ready", TASK_NOT_READY, unmet)
        task.normalised_matrix = _normalised_matrix(task)
        task.state = TaskState.ACTIVE
        task.save(update_fields=["normalised_matrix", "state"])
        Iteration.objects.create(task=task, number=1, state=IterationState.OPEN)
    return _detail_for(task, user)


def cancel_task(user: AbstractBaseUser, task_id: int) -> TaskDetail:
    """Cancel an active task; its iterations and submissions stay as history.

    A draft is deleted rather than cancelled, so only an active task qualifies.
    """
    with transaction.atomic():
        task = _coordinator_task(user, task_id)
        if task.state != TaskState.ACTIVE:
            raise errors.Conflict("task_not_active", TASK_NOT_ACTIVE)
        task.state = TaskState.CANCELLED
        task.save(update_fields=["state"])
    return _detail_for(task, user)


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
    task = _member_task(user, task_id, lock=lock)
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
    if len(active) - len(eliminated) == task.t or iteration.number == task.max_iterations:
        task.state = TaskState.FINISHED
        task.save(update_fields=["state"])
    else:
        Iteration.objects.create(task=task, number=iteration.number + 1)
    return {"boundary": _boundary_json(elimination.boundary), "eliminated": eliminated}
