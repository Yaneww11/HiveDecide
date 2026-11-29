from datetime import datetime
from typing import Annotated, Any

from ninja import Schema
from pydantic import Field, StringConstraints

from hive_decide.apps.decisions.models import (
    Aggregation,
    AgreementCoefficient,
    GroupMethod,
    IndividualMethod,
    TaskState,
)
from hive_decide.apps.decisions.services import TaskRole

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


class MatrixOut(Schema):
    # Typed by the matrix ticket; until then every task's matrix is empty.
    alternatives: list[Any]
    criteria: list[Any]
    scores: list[list[float | None]]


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


class CoordinatorTaskOut(ParticipantTaskOut):
    """The participant view plus what only the coordinator may see."""

    join_code: str
    is_participant: bool
