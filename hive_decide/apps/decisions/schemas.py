from datetime import datetime
from typing import Annotated, Any

from ninja import Schema
from pydantic import Field, StringConstraints

from hive_decide.apps.decisions.models import (
    Aggregation,
    AgreementCoefficient,
    ChosenSource,
    Direction,
    GroupMethod,
    IndividualMethod,
    IterationState,
    LeaderDecision,
    TaskState,
)
from hive_decide.apps.decisions.services.drafts import TaskRole
from hive_decide.apps.decisions.services.iterations import WeightMethod

# Blank names pass here so the service can answer with its own `name_invalid` code.
TaskName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
PositiveCount = Annotated[int, Field(ge=1)]


class TaskCreateIn(Schema):
    name: TaskName
    group_method: GroupMethod


class TaskUpdateIn(Schema):
    """Every field is optional; the `None` defaults are never validated, so an explicit
    null is rejected and an omitted field is left out by `exclude_unset`."""

    name: TaskName = None  # type: ignore[assignment]
    group_method: GroupMethod = None  # type: ignore[assignment]
    aggregation: Aggregation = None  # type: ignore[assignment]
    agreement_coefficient: AgreementCoefficient = None  # type: ignore[assignment]
    max_iterations: PositiveCount = None  # type: ignore[assignment]
    t: PositiveCount = None  # type: ignore[assignment]
    q: PositiveCount = None  # type: ignore[assignment]


class TaskSummaryOut(Schema):
    id: int
    name: str
    state: TaskState
    group_method: GroupMethod
    role: TaskRole
    created_at: datetime


MatrixItemName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
# `allow_inf_nan` matters: the JSON parser accepts the NaN and Infinity literals.
# `strict` rejects `true` and numeric strings, which lax mode would turn into floats.
ScoreValue = Annotated[float, Field(gt=0, allow_inf_nan=False, strict=True)]


class AlternativeIn(Schema):
    name: MatrixItemName


class CriterionIn(Schema):
    name: MatrixItemName
    direction: Direction


class MatrixIn(Schema):
    """The whole matrix; `scores[i][j]` is alternative i on criterion j, `null` when empty.

    Size, shape and duplicate names are service rules with their own codes.
    """

    alternatives: list[AlternativeIn]
    criteria: list[CriterionIn]
    scores: list[list[ScoreValue | None]]


class AlternativeOut(Schema):
    id: int
    name: str


class CriterionOut(Schema):
    id: int
    name: str
    direction: Direction


class MatrixOut(Schema):
    alternatives: list[AlternativeOut]
    criteria: list[CriterionOut]
    scores: list[list[float | None]]


class CurrentIterationOut(Schema):
    """The highest-numbered iteration; `has_submitted` is about the caller."""

    number: int
    state: IterationState
    submitted_count: int
    participant_count: int
    has_submitted: bool


class IterationSummaryOut(Schema):
    """One iteration in the history, the same for every role; `has_submitted` is about the
    caller and `closed_at` is null while the iteration is open."""

    number: int
    state: IterationState
    submitted_count: int
    participant_count: int
    has_submitted: bool
    closed_at: datetime | None


class ParticipantTaskOut(Schema):
    id: int
    name: str
    state: TaskState
    group_method: GroupMethod
    individual_method: IndividualMethod
    aggregation: Aggregation
    agreement_coefficient: AgreementCoefficient
    max_iterations: int
    t: int | None
    q: int | None
    created_at: datetime
    matrix: MatrixOut
    current_iteration: CurrentIterationOut | None


class CoordinatorTaskOut(ParticipantTaskOut):
    """The participant view plus what only the coordinator may see."""

    join_code: str
    is_participant: bool


class JoinIn(Schema):
    """Any spelling of a join code; the service normalises it before the lookup."""

    code: str


class ParticipantOut(Schema):
    """A participant as other members see them: no email."""

    id: int
    user_id: int
    display_name: str
    joined_at: datetime


class JoinCodeOut(Schema):
    """The new code; only the coordinator ever sees one."""

    join_code: str


# `strict` and `allow_inf_nan` as for `ScoreValue`; zero is a valid direct weight.
DirectWeight = Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)]


class ComparisonIn(Schema):
    """`value` says how much more important `first` is than `second`, on Saaty's scale."""

    first: int
    second: int
    value: Annotated[float, Field(gt=0, allow_inf_nan=False, strict=True)]


class WeightsIn(Schema):
    """Trial or submitted weights: `weights` for `direct`, `comparisons` for `ahp`.

    One flat schema rather than a union tagged by `method`: a tagged union puts the
    tag into error paths (`direct.weights.12`). Which field a method needs is checked
    by the service.
    """

    method: WeightMethod
    weights: dict[str, DirectWeight] = None  # type: ignore[assignment]
    comparisons: list[ComparisonIn] = None  # type: ignore[assignment]


class PreviewOut(Schema):
    """One ЛВР's computation; vectors keyed by criterion or alternative id."""

    weights: dict[str, float]
    cr: float | None
    consistent: bool
    individual_results: dict[str, float]
    ranking: list[list[int]]


class OwnSubmissionOut(Schema):
    """An ЛВР's own submission: the weights as entered and what was computed from them."""

    id: int
    entered_weights: dict[str, Any]
    weights: dict[str, float]
    cr: float | None
    individual_results: dict[str, float]
    ranking: list[list[int]]
    submitted_at: datetime


class SubmissionOut(OwnSubmissionOut):
    """A new submission, with the number of the iteration it went to."""

    iteration: int


class GroupResultOut(Schema):
    """One alternative's group result: the Borda total, and the Copeland score or null."""

    borda: float
    copeland: int | None


class GroupOut(Schema):
    """The group outcome of a closed iteration; `average_coefficient` is the task's selected
    agreement coefficient averaged over the ЛВР."""

    results: dict[str, GroupResultOut]
    ranking: list[list[int]]
    average_coefficient: float


class CopelandBoundaryOut(Schema):
    c: int
    b: float


class EliminationOut(Schema):
    """BIMBee1: the boundary b_q (a Borda total, or `{c, b}` under Copeland) and what went."""

    boundary: float | CopelandBoundaryOut
    eliminated: list[int]


class ChosenOut(Schema):
    """The GCBIM leader's choice: the iteration's ranking and what happens next.

    No submission id and no owner: an ЛВР does not learn whose ranking was chosen.
    """

    source: ChosenSource
    ranking: list[list[int]]
    decision: LeaderDecision


class AgreementOut(Schema):
    """One ЛВР's agreement with the group ranking: the selected coefficient and the distance."""

    coefficient: float
    distance: float


class IterationOut(Schema):
    """The fields every role sees; `group` is null while the iteration is open."""

    number: int
    state: IterationState
    closed_at: datetime | None
    active_alternatives: list[int]
    submitted_count: int
    participant_count: int
    group: GroupOut | None
    elimination: EliminationOut | None
    chosen: ChosenOut | None


class ParticipantIterationOut(IterationOut):
    """An ЛВР's view: the common fields and their own submission and agreement only."""

    own_submission: OwnSubmissionOut | None
    own_agreement: AgreementOut | None


class SubmitterOut(Schema):
    """An ЛВР who has submitted in the iteration: who, not what."""

    participant_id: int
    name: str


class LeaderSubmissionOut(Schema):
    """One ЛВР's submission as the GCBIM leader sees it: the ranking and the agreement with
    the group ranking, never the weights. `submission_id` is what a leader choice names."""

    submission_id: int
    participant_id: int
    name: str
    ranking: list[list[int]]
    coefficient: float
    distance: float


class LeaderChosenOut(ChosenOut):
    """The leader's choice with the chosen submission's id, null when the source is `group`."""

    submission_id: int | None


class LeaderIterationOut(ParticipantIterationOut):
    """The GCBIM leader's view: the participant view, who has submitted and, once closed,
    every ЛВР's submission."""

    chosen: LeaderChosenOut | None
    submitted_by: list[SubmitterOut]
    submissions: list[LeaderSubmissionOut] | None


class ObserverIterationOut(IterationOut):
    """A BIMBee1 coordinator's view who is not an ЛВР: the common fields and who has
    submitted, never anyone's ranking, weights or agreement."""

    submitted_by: list[SubmitterOut]


class LeaderChoiceIn(Schema):
    """The GCBIM leader's ranking of a closed iteration and what happens next.

    `submission_id` names the chosen submission; whether it must be given follows from
    `source` and is checked by the service.
    """

    source: ChosenSource
    submission_id: int | None = None
    decision: LeaderDecision


class ResultOut(Schema):
    """The final result by alternative ids; names come from the task's matrix.

    `source` is the GCBIM leader's choice of the last ranking, null under BIMBee1.
    """

    iteration: int
    ranking: list[list[int]]
    winners: list[int]
    source: ChosenSource | None
