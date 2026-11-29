"""Tasks, their decision matrix, participants, iterations and submissions.

Every invariant a single table can express is also a named database
constraint, so a bug in a service cannot store an invalid row. Positive float
columns also check `< Infinity`: PostgreSQL treats NaN and Infinity as greater
than 0 and orders NaN above Infinity, so this one bound rejects both.
"""

import math
from typing import ClassVar

from django.conf import settings
from django.db import models


class TaskState(models.TextChoices):
    DRAFT = "draft"
    ACTIVE = "active"
    FINISHED = "finished"
    CANCELLED = "cancelled"


class GroupMethod(models.TextChoices):
    GCBIM = "gcbim", "GCBIM"
    BIMBEE1 = "bimbee1", "BIMBee1"


class IndividualMethod(models.TextChoices):
    WSM = "wsm", "WSM"


class Aggregation(models.TextChoices):
    BORDA = "borda"
    COPELAND = "copeland"


class AgreementCoefficient(models.TextChoices):
    SPEARMAN = "spearman"
    KENDALL = "kendall"


class Direction(models.TextChoices):
    MAX = "max"
    MIN = "min"


class IterationState(models.TextChoices):
    OPEN = "open"
    CLOSED = "closed"
    RESOLVED = "resolved"


class ChosenSource(models.TextChoices):
    GROUP = "group"
    SUBMISSION = "submission"


class LeaderDecision(models.TextChoices):
    CONTINUE = "continue"
    FINISH = "finish"


class Task(models.Model):
    """A decision problem run by a coordinator: parameters, matrix and life cycle."""

    coordinator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="coordinated_tasks"
    )
    name = models.CharField(max_length=200)
    state = models.CharField(max_length=10, choices=TaskState, default=TaskState.DRAFT)
    group_method = models.CharField(max_length=10, choices=GroupMethod)
    individual_method = models.CharField(
        max_length=10, choices=IndividualMethod, default=IndividualMethod.WSM
    )
    aggregation = models.CharField(max_length=10, choices=Aggregation, default=Aggregation.BORDA)
    agreement_coefficient = models.CharField(
        max_length=10, choices=AgreementCoefficient, default=AgreementCoefficient.SPEARMAN
    )
    max_iterations = models.PositiveIntegerField(default=5)
    t = models.PositiveIntegerField(null=True, blank=True)
    q = models.PositiveIntegerField(null=True, blank=True)
    join_code = models.CharField(max_length=8)
    normalised_matrix = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=models.Q(max_iterations__gte=1), name="task_max_iterations_positive"
            ),
            # t and q exist exactly under BIMBee1; their upper bounds depend on
            # the number of alternatives and are checked at start. A CHECK passes
            # on NULL, so `t >= 1` alone would let a missing t through.
            models.CheckConstraint(
                condition=(
                    models.Q(
                        group_method=GroupMethod.BIMBEE1,
                        t__isnull=False,
                        q__isnull=False,
                        t__gte=1,
                        q__gte=1,
                    )
                    | models.Q(group_method=GroupMethod.GCBIM, t__isnull=True, q__isnull=True)
                ),
                name="task_bimbee1_params",
            ),
            models.UniqueConstraint(fields=["join_code"], name="task_join_code_unique"),
        ]

    def __str__(self) -> str:
        return self.name


class Alternative(models.Model):
    """One option the group ranks; `eliminated_in` is set when BIMBee1 drops it."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="alternatives")
    name = models.CharField(max_length=100)
    position = models.PositiveIntegerField()
    eliminated_in = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["task", "position"], name="alternative_position_unique"
            ),
            models.CheckConstraint(
                condition=models.Q(eliminated_in__gte=1), name="alternative_eliminated_in_positive"
            ),
        ]

    def __str__(self) -> str:
        return self.name


class Criterion(models.Model):
    """A dimension the alternatives are compared on, maximised or minimised."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="criteria")
    name = models.CharField(max_length=100)
    direction = models.CharField(max_length=3, choices=Direction)
    position = models.PositiveIntegerField()

    class Meta:
        verbose_name_plural = "criteria"
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["task", "position"], name="criterion_position_unique"),
        ]

    def __str__(self) -> str:
        return self.name


class Score(models.Model):
    """The value of one alternative on one criterion: a cell of the decision matrix.

    That the alternative and the criterion belong to the same task is ensured by
    the matrix service; a single-table constraint cannot express it.
    """

    alternative = models.ForeignKey(Alternative, on_delete=models.CASCADE, related_name="scores")
    criterion = models.ForeignKey(Criterion, on_delete=models.CASCADE, related_name="scores")
    value = models.FloatField()

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["alternative", "criterion"], name="score_cell_unique"),
            models.CheckConstraint(
                condition=models.Q(value__gt=0, value__lt=math.inf), name="score_value_positive"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.alternative_id}/{self.criterion_id}: {self.value}"


class Participant(models.Model):
    """The membership record that makes a user an ЛВР of one task.

    `influence` is the ЛВР's тежест λₑ on the group ranking (not a criterion
    тегло); it is equal for everyone in v1 and exists so weighted Borda needs
    no schema change.
    """

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="participants")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="participations"
    )
    influence = models.FloatField(default=1.0)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["task", "user"], name="participant_user_unique"),
            models.CheckConstraint(
                condition=models.Q(influence__gt=0, influence__lt=math.inf),
                name="participant_influence_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} in {self.task_id}"


class Iteration(models.Model):
    """One round of a task: submissions, then a frozen snapshot of the group results.

    The snapshot is written once when the iteration closes (ADR-0001). The
    chosen source, chosen submission and leader decision are the GCBIM
    leader's choice; they stay empty under BIMBee1, which the services enforce
    because the group method lives on the task.
    """

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="iterations")
    number = models.PositiveIntegerField()
    state = models.CharField(max_length=10, choices=IterationState, default=IterationState.OPEN)
    snapshot = models.JSONField(null=True, blank=True)
    # NULL rather than "" means "not chosen yet": the choice constraint below
    # and the services test for IS NULL, and "" would be a second empty value.
    chosen_source = models.CharField(  # noqa: DJ001
        max_length=10, choices=ChosenSource, null=True, blank=True
    )
    chosen_submission = models.ForeignKey(
        "Submission",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    leader_decision = models.CharField(  # noqa: DJ001
        max_length=10, choices=LeaderDecision, null=True, blank=True
    )
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["task", "number"], name="iteration_number_unique"),
            models.CheckConstraint(
                condition=models.Q(number__gte=1), name="iteration_number_positive"
            ),
            # `chosen_source IS NOT NULL` is spelled out because a CHECK passes on
            # NULL: without it a NULL source with a submission would slip through.
            models.CheckConstraint(
                condition=(
                    models.Q(
                        chosen_source__isnull=False,
                        chosen_source=ChosenSource.SUBMISSION,
                        chosen_submission__isnull=False,
                    )
                    | (
                        models.Q(chosen_submission__isnull=True)
                        & (
                            models.Q(chosen_source__isnull=True)
                            | models.Q(chosen_source=ChosenSource.GROUP)
                        )
                    )
                ),
                name="iteration_chosen_submission_matches_source",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.task_id} #{self.number}"


class Submission(models.Model):
    """One ЛВР's weights and computed ranking in one iteration; never updated."""

    iteration = models.ForeignKey(Iteration, on_delete=models.CASCADE, related_name="submissions")
    participant = models.ForeignKey(
        Participant, on_delete=models.PROTECT, related_name="submissions"
    )
    entered_weights = models.JSONField()
    results = models.JSONField()
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["iteration", "participant"], name="submission_participant_unique"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.participant_id} in {self.iteration_id}"
