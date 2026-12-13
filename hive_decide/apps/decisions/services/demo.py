"""Demo data for trying the frontend: demo users and two draft tasks on thesis Table 2.1.

Every write goes through the existing services, the same path the API takes.
"""

from typing import Any, NamedTuple

from django.contrib.auth import get_user_model
from django.contrib.auth.base_user import AbstractBaseUser
from django.db import transaction

from hive_decide.apps.accounts.services import register_user
from hive_decide.apps.decisions.models import (
    Aggregation,
    AgreementCoefficient,
    Direction,
    GroupMethod,
    Task,
)
from hive_decide.apps.decisions.services import drafts

User = get_user_model()


class DemoUser(NamedTuple):
    email: str
    display_name: str


PASSWORD = "hive-demo-pass"
COORDINATOR = DemoUser("coordinator@demo.hivedecide.test", "Coordinator")
EXPERTS = [
    DemoUser("e1@demo.hivedecide.test", "E1"),
    DemoUser("e2@demo.hivedecide.test", "E2"),
    DemoUser("e3@demo.hivedecide.test", "E3"),
]
DEMO_USERS = [COORDINATOR, *EXPERTS]
GCBIM_NAME = "Demo: GCBIM on Table 2.1"
BIMBEE1_NAME = "Demo: BIMBee1 on Table 2.1"

# Thesis Table 2.1: a1 … a4 on price (min), quality and support (max).
ALTERNATIVES = ["a1", "a2", "a3", "a4"]
CRITERIA = [("price", Direction.MIN), ("quality", Direction.MAX), ("support", Direction.MAX)]
SCORES: list[list[float | None]] = [
    [30.0, 8.0, 5.0],
    [25.0, 6.0, 7.0],
    [20.0, 10.0, 5.0],
    [40.0, 9.0, 10.0],
]


def seed_demo() -> list[str]:
    """Create whatever demo data is missing; returns what was created, in order.

    Idempotent: an existing user is reused, and a task its coordinator already has under
    the same name is not created again, so a second run returns an empty list.
    """
    created: list[str] = []
    with transaction.atomic():
        coordinator, new_user = _get_or_register_user(COORDINATOR)
        created += new_user
        experts = []
        for expert in EXPERTS:
            user, new_user = _get_or_register_user(expert)
            experts.append(user)
            created += new_user
        e1, e2, e3 = experts
        created += _create_task_once(
            e1,
            GCBIM_NAME,
            GroupMethod.GCBIM,
            {
                "aggregation": Aggregation.BORDA,
                "agreement_coefficient": AgreementCoefficient.SPEARMAN,
                "max_iterations": 3,
            },
            joining=[e2, e3],
        )
        created += _create_task_once(
            coordinator,
            BIMBEE1_NAME,
            GroupMethod.BIMBEE1,
            {"aggregation": Aggregation.BORDA, "t": 1, "q": 1, "max_iterations": 3},
            joining=[e1, e2, e3],
        )
    return created


def _get_or_register_user(demo_user: DemoUser) -> tuple[AbstractBaseUser, list[str]]:
    """The user with this email, registered first when missing, and what was created."""
    existing = User.objects.filter(email__iexact=demo_user.email).first()
    if existing is not None:
        return existing, []
    user = register_user(demo_user.email, demo_user.display_name, PASSWORD)
    return user, [demo_user.email]


def _create_task_once(
    coordinator: AbstractBaseUser,
    name: str,
    group_method: GroupMethod,
    parameters: dict[str, Any],
    joining: list[AbstractBaseUser],
) -> list[str]:
    """Set up a draft task unless its coordinator already has one with this name;
    returns what was created."""
    if Task.objects.filter(coordinator=coordinator, name=name).exists():
        return []
    task = drafts.create_task(coordinator, name, group_method).task
    drafts.update_task(coordinator, task.pk, parameters)
    drafts.replace_matrix(coordinator, task.pk, ALTERNATIVES, CRITERIA, SCORES)
    for user in joining:
        drafts.join_task(user, task.join_code)
    return [f"task {name!r}"]
