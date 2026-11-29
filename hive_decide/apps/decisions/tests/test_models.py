"""Database constraints of the `decisions` models: each rejects a bad direct insert."""

import math
from itertools import count
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError

from hive_decide.apps.decisions.models import (
    Alternative,
    ChosenSource,
    Criterion,
    Direction,
    GroupMethod,
    Iteration,
    Participant,
    Score,
    Submission,
    Task,
)

User = get_user_model()

_unique_suffix = count()


def make_user(email: str = "coordinator@x.bg") -> Any:
    return User.objects.create_user(email, "Someone", "s3cret-pass-phrase")


def make_task(**fields: Any) -> Task:
    fields.setdefault("coordinator", make_user(f"coordinator{next(_unique_suffix)}@x.bg"))
    fields.setdefault("name", "Choose a laptop")
    fields.setdefault("group_method", GroupMethod.GCBIM)
    fields.setdefault("join_code", f"CODE{next(_unique_suffix):04d}")
    return Task.objects.create(**fields)


@pytest.mark.django_db
def test_task_accepts_one_iteration() -> None:
    task = make_task(max_iterations=1)

    task.refresh_from_db()
    assert task.max_iterations == 1


@pytest.mark.django_db
def test_task_rejects_zero_iterations() -> None:
    with pytest.raises(IntegrityError, match="task_max_iterations_positive"):
        make_task(max_iterations=0)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "fields",
    [
        {"group_method": GroupMethod.GCBIM},
        {"group_method": GroupMethod.BIMBEE1, "t": 1, "q": 1},
        {"group_method": GroupMethod.BIMBEE1, "t": 3, "q": 2},
    ],
)
def test_task_accepts_valid_group_method_params(fields: dict[str, Any]) -> None:
    make_task(**fields)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "fields",
    [
        {"group_method": GroupMethod.BIMBEE1},
        {"group_method": GroupMethod.BIMBEE1, "t": 1},
        {"group_method": GroupMethod.BIMBEE1, "q": 1},
        {"group_method": GroupMethod.BIMBEE1, "t": 0, "q": 1},
        {"group_method": GroupMethod.BIMBEE1, "t": 1, "q": 0},
        {"group_method": GroupMethod.GCBIM, "t": 1},
        {"group_method": GroupMethod.GCBIM, "q": 1},
    ],
)
def test_task_rejects_invalid_group_method_params(fields: dict[str, Any]) -> None:
    with pytest.raises(IntegrityError, match="task_bimbee1_params"):
        make_task(**fields)


@pytest.mark.django_db
def test_task_rejects_duplicate_join_code() -> None:
    make_task(join_code="ABCDEFGH")
    make_task(join_code="ABCDEFGJ")

    with pytest.raises(IntegrityError, match="task_join_code_unique"):
        make_task(join_code="ABCDEFGH")


@pytest.mark.django_db
def test_alternatives_of_a_task_take_distinct_positions() -> None:
    task = make_task()
    Alternative.objects.create(task=task, name="A", position=0)
    Alternative.objects.create(task=task, name="B", position=1)
    Alternative.objects.create(task=make_task(), name="A", position=0)

    with pytest.raises(IntegrityError, match="alternative_position_unique"):
        Alternative.objects.create(task=task, name="C", position=1)


@pytest.mark.django_db
@pytest.mark.parametrize("eliminated_in", [None, 1])
def test_alternative_accepts_no_elimination_or_elimination_in_first_iteration(
    eliminated_in: int | None,
) -> None:
    Alternative.objects.create(task=make_task(), name="A", position=0, eliminated_in=eliminated_in)


@pytest.mark.django_db
def test_alternative_rejects_elimination_in_iteration_zero() -> None:
    with pytest.raises(IntegrityError, match="alternative_eliminated_in_positive"):
        Alternative.objects.create(task=make_task(), name="A", position=0, eliminated_in=0)


@pytest.mark.django_db
def test_criteria_of_a_task_take_distinct_positions() -> None:
    task = make_task()
    Criterion.objects.create(task=task, name="Price", direction=Direction.MIN, position=0)
    Criterion.objects.create(task=task, name="Speed", direction=Direction.MAX, position=1)
    Criterion.objects.create(task=make_task(), name="Price", direction=Direction.MIN, position=0)

    with pytest.raises(IntegrityError, match="criterion_position_unique"):
        Criterion.objects.create(task=task, name="Weight", direction=Direction.MIN, position=1)


def make_cell() -> tuple[Alternative, Criterion]:
    task = make_task()
    alternative = Alternative.objects.create(task=task, name="A", position=0)
    criterion = Criterion.objects.create(
        task=task, name="Price", direction=Direction.MIN, position=0
    )
    return alternative, criterion


@pytest.mark.django_db
def test_score_rejects_a_second_value_for_the_same_cell() -> None:
    alternative, criterion = make_cell()
    Score.objects.create(alternative=alternative, criterion=criterion, value=12.5)

    with pytest.raises(IntegrityError, match="score_cell_unique"):
        Score.objects.create(alternative=alternative, criterion=criterion, value=3.0)


@pytest.mark.django_db
def test_score_accepts_a_small_positive_value() -> None:
    alternative, criterion = make_cell()

    Score.objects.create(alternative=alternative, criterion=criterion, value=1e-6)


@pytest.mark.django_db
# PostgreSQL orders NaN above Infinity and treats both as greater than 0.
@pytest.mark.parametrize("value", [0.0, -1.0, math.inf, math.nan])
def test_score_rejects_a_value_that_is_not_positive_and_finite(value: float) -> None:
    alternative, criterion = make_cell()

    with pytest.raises(IntegrityError, match="score_value_positive"):
        Score.objects.create(alternative=alternative, criterion=criterion, value=value)


@pytest.mark.django_db
def test_user_joins_a_task_once() -> None:
    task = make_task()
    user = make_user("member@x.bg")
    Participant.objects.create(task=task, user=user)
    Participant.objects.create(task=make_task(), user=user)

    with pytest.raises(IntegrityError, match="participant_user_unique"):
        Participant.objects.create(task=task, user=user)


@pytest.mark.django_db
def test_participant_influence_defaults_to_one() -> None:
    participant = Participant.objects.create(task=make_task(), user=make_user("member@x.bg"))

    participant.refresh_from_db()
    assert participant.influence == 1.0


@pytest.mark.django_db
@pytest.mark.parametrize("influence", [0.0, -0.5, math.inf, math.nan])
def test_participant_rejects_an_influence_that_is_not_positive_and_finite(
    influence: float,
) -> None:
    with pytest.raises(IntegrityError, match="participant_influence_positive"):
        Participant.objects.create(
            task=make_task(), user=make_user("member@x.bg"), influence=influence
        )


@pytest.mark.django_db
def test_iterations_of_a_task_take_distinct_numbers() -> None:
    task = make_task()
    Iteration.objects.create(task=task, number=1)
    Iteration.objects.create(task=task, number=2)
    Iteration.objects.create(task=make_task(), number=1)

    with pytest.raises(IntegrityError, match="iteration_number_unique"):
        Iteration.objects.create(task=task, number=2)


@pytest.mark.django_db
def test_iteration_accepts_number_one() -> None:
    Iteration.objects.create(task=make_task(), number=1)


@pytest.mark.django_db
def test_iteration_rejects_number_zero() -> None:
    with pytest.raises(IntegrityError, match="iteration_number_positive"):
        Iteration.objects.create(task=make_task(), number=0)


def make_submission(iteration: Iteration, participant: Participant) -> Submission:
    return Submission.objects.create(
        iteration=iteration,
        participant=participant,
        entered_weights={"mode": "direct", "values": {}},
        results={},
    )


@pytest.mark.django_db
def test_participant_submits_once_per_iteration() -> None:
    task = make_task()
    participant = Participant.objects.create(task=task, user=make_user("member@x.bg"))
    first = Iteration.objects.create(task=task, number=1)
    second = Iteration.objects.create(task=task, number=2)
    make_submission(first, participant)
    make_submission(second, participant)

    with pytest.raises(IntegrityError, match="submission_participant_unique"):
        make_submission(first, participant)


def make_iteration_with_submission() -> tuple[Iteration, Submission]:
    task = make_task()
    participant = Participant.objects.create(task=task, user=make_user("member@x.bg"))
    iteration = Iteration.objects.create(task=task, number=1)
    return iteration, make_submission(iteration, participant)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("source", "with_submission"),
    [(None, False), (ChosenSource.GROUP, False), (ChosenSource.SUBMISSION, True)],
)
def test_iteration_accepts_a_consistent_choice(
    source: ChosenSource | None, with_submission: bool
) -> None:
    iteration, submission = make_iteration_with_submission()
    iteration.chosen_source = source
    iteration.chosen_submission = submission if with_submission else None

    iteration.save()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("source", "with_submission"),
    [(None, True), (ChosenSource.GROUP, True), (ChosenSource.SUBMISSION, False)],
)
def test_iteration_rejects_an_inconsistent_choice(
    source: ChosenSource | None, with_submission: bool
) -> None:
    iteration, submission = make_iteration_with_submission()
    iteration.chosen_source = source
    iteration.chosen_submission = submission if with_submission else None

    with pytest.raises(IntegrityError, match="iteration_chosen_submission_matches_source"):
        iteration.save()
