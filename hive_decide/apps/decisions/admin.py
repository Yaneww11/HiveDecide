"""Read-only admin views of the decisions models, a development tool only.

Edits would bypass the services and their role and state checks, so the
admin can list and view rows but not add, change or delete them.
"""

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from hive_decide.apps.decisions.models import (
    Alternative,
    Criterion,
    Iteration,
    Participant,
    Score,
    Submission,
    Task,
)


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(Task)
class TaskAdmin(ReadOnlyAdmin):
    list_display = ("id", "name", "coordinator", "state", "group_method", "created_at")


@admin.register(Alternative)
class AlternativeAdmin(ReadOnlyAdmin):
    list_display = ("id", "task", "position", "name", "eliminated_in")


@admin.register(Criterion)
class CriterionAdmin(ReadOnlyAdmin):
    list_display = ("id", "task", "position", "name", "direction")


@admin.register(Score)
class ScoreAdmin(ReadOnlyAdmin):
    list_display = ("id", "alternative", "criterion", "value")


@admin.register(Participant)
class ParticipantAdmin(ReadOnlyAdmin):
    list_display = ("id", "task", "user", "influence", "joined_at")


@admin.register(Iteration)
class IterationAdmin(ReadOnlyAdmin):
    list_display = ("id", "task", "number", "state", "chosen_source", "leader_decision")


@admin.register(Submission)
class SubmissionAdmin(ReadOnlyAdmin):
    list_display = ("id", "iteration", "participant", "submitted_at")
