"""Joining with a code, the participant list, removing participants and new join codes."""

from typing import Any

import pytest

from hive_decide.apps.decisions.models import Participant, Task
from hive_decide.apps.decisions.tests.helpers import (
    NOT_COORDINATOR,
    TASK_NOT_DRAFT,
    TASK_NOT_FOUND,
    TASKS_URL,
    client_for,
    create_task,
    join,
    set_state,
    task_url,
)

JOIN_URL = f"{TASKS_URL}/join"

JOIN_CODE_INVALID = {
    "code": "join_code_invalid",
    "detail": "No task has this join code.",
    "errors": {},
}
PARTICIPANT_NOT_FOUND = {
    "code": "participant_not_found",
    "detail": "This task has no such participant.",
    "errors": {},
}
LEADER_MUST_PARTICIPATE = {
    "code": "leader_must_participate",
    "detail": "The coordinator of a GCBIM task is its leader and must stay a participant.",
    "errors": {},
}


def join_with_code(user: Any, code: str):
    return client_for(user).post(JOIN_URL, {"code": code}, content_type="application/json")


def participants_url(task_id: int) -> str:
    return f"{task_url(task_id)}/participants"


def remove_participant(user: Any, task_id: int, participant_id: int):
    return client_for(user).delete(f"{participants_url(task_id)}/{participant_id}")


def new_join_code(user: Any, task_id: int):
    return client_for(user).post(f"{task_url(task_id)}/join-code")


def participant_id(task_id: int, user: Any) -> int:
    return Participant.objects.get(task_id=task_id, user=user).pk


# Joining


@pytest.mark.django_db
def test_join_adds_the_caller_and_returns_the_participant_view(coordinator, member) -> None:
    created = create_task(coordinator).json()

    response = join_with_code(member, created["join_code"])

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == created["id"]
    assert "join_code" not in body
    assert "is_participant" not in body
    assert Participant.objects.filter(task_id=created["id"], user=member).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("spelling", ["lower", "dashed", "spaced"])
def test_join_normalises_the_code(coordinator, member, spelling: str) -> None:
    created = create_task(coordinator).json()
    code = created["join_code"]
    typed = {
        "lower": code.lower(),
        "dashed": f"{code[:4]}-{code[4:]}".lower(),
        "spaced": f" {code[:4]} {code[4:]} ",
    }[spelling]

    response = join_with_code(member, typed)

    assert response.status_code == 200
    assert Participant.objects.filter(task_id=created["id"], user=member).exists()


@pytest.mark.django_db
def test_joining_again_succeeds_without_a_new_record(coordinator, member) -> None:
    created = create_task(coordinator).json()
    join_with_code(member, created["join_code"])

    response = join_with_code(member, created["join_code"])

    assert response.status_code == 200
    assert Participant.objects.filter(task_id=created["id"], user=member).count() == 1


@pytest.mark.django_db
def test_a_bimbee1_coordinator_becomes_a_participant_by_joining(coordinator) -> None:
    created = create_task(coordinator, group_method="bimbee1").json()

    response = join_with_code(coordinator, created["join_code"])

    assert response.status_code == 200
    body = response.json()
    assert body["is_participant"] is True
    assert body["join_code"] == created["join_code"]
    assert Participant.objects.filter(task_id=created["id"], user=coordinator).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["", "ZZZZZZZZ", "not a code at all"])
def test_join_with_an_unknown_code_gives_join_code_invalid(coordinator, member, code) -> None:
    create_task(coordinator)

    response = join_with_code(member, code)

    assert response.status_code == 404
    assert response.json() == JOIN_CODE_INVALID
    assert not Participant.objects.filter(user=member).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["active", "finished", "cancelled"])
def test_join_of_a_started_task_gives_task_not_draft(coordinator, member, state: str) -> None:
    created = create_task(coordinator).json()
    set_state(created["id"], state)

    response = join_with_code(member, created["join_code"])

    assert response.status_code == 409
    assert response.json() == TASK_NOT_DRAFT
    assert not Participant.objects.filter(user=member).exists()


@pytest.mark.django_db
def test_join_without_a_code_gives_validation_error(member) -> None:
    response = client_for(member).post(JOIN_URL, {}, content_type="application/json")

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


# Listing participants


@pytest.mark.django_db
def test_members_see_the_participants_in_joining_order_without_emails(coordinator, member) -> None:
    task_id = create_task(coordinator).json()["id"]
    join(task_id, member)
    coordinator_record = Participant.objects.get(task_id=task_id, user=coordinator)
    member_record = Participant.objects.get(task_id=task_id, user=member)

    for caller in (coordinator, member):
        response = client_for(caller).get(participants_url(task_id))

        assert response.status_code == 200
        body = response.json()
        assert body == [
            {
                "id": coordinator_record.pk,
                "user_id": coordinator.pk,
                "display_name": "coordinator",
                "joined_at": body[0]["joined_at"],
            },
            {
                "id": member_record.pk,
                "user_id": member.pk,
                "display_name": "member",
                "joined_at": body[1]["joined_at"],
            },
        ]


@pytest.mark.django_db
def test_a_bimbee1_coordinator_who_has_not_joined_sees_an_empty_list(coordinator) -> None:
    task_id = create_task(coordinator, group_method="bimbee1").json()["id"]

    response = client_for(coordinator).get(participants_url(task_id))

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "active"])
def test_participants_for_a_non_member_give_task_not_found(
    coordinator, stranger, state: str
) -> None:
    task_id = create_task(coordinator).json()["id"]
    set_state(task_id, state)

    response = client_for(stranger).get(participants_url(task_id))

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


# Removing participants


@pytest.mark.django_db
def test_the_coordinator_removes_a_participant(coordinator, member) -> None:
    task_id = create_task(coordinator).json()["id"]
    join(task_id, member)

    response = remove_participant(coordinator, task_id, participant_id(task_id, member))

    assert response.status_code == 204
    assert not Participant.objects.filter(task_id=task_id, user=member).exists()


@pytest.mark.django_db
def test_a_participant_leaves_and_loses_access(coordinator, member) -> None:
    task_id = create_task(coordinator).json()["id"]
    join(task_id, member)

    response = remove_participant(member, task_id, participant_id(task_id, member))

    assert response.status_code == 204
    assert client_for(member).get(task_url(task_id)).json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_a_bimbee1_coordinator_removes_their_own_record(coordinator) -> None:
    created = create_task(coordinator, group_method="bimbee1").json()
    join_with_code(coordinator, created["join_code"])

    response = remove_participant(
        coordinator, created["id"], participant_id(created["id"], coordinator)
    )

    assert response.status_code == 204
    assert not Participant.objects.filter(task_id=created["id"]).exists()


@pytest.mark.django_db
def test_a_participant_removing_someone_else_gives_not_coordinator(
    coordinator, member, stranger
) -> None:
    task_id = create_task(coordinator).json()["id"]
    join(task_id, member)
    join(task_id, stranger)

    for target in (stranger, coordinator):
        response = remove_participant(member, task_id, participant_id(task_id, target))

        assert response.status_code == 403
        assert response.json() == NOT_COORDINATOR
    assert Participant.objects.filter(task_id=task_id).count() == 3


@pytest.mark.django_db
def test_the_gcbim_coordinator_removing_their_own_record_gives_leader_must_participate(
    coordinator,
) -> None:
    task_id = create_task(coordinator).json()["id"]

    response = remove_participant(coordinator, task_id, participant_id(task_id, coordinator))

    assert response.status_code == 409
    assert response.json() == LEADER_MUST_PARTICIPATE
    assert Participant.objects.filter(task_id=task_id, user=coordinator).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("caller", ["coordinator", "member"])
def test_removing_from_a_started_task_gives_task_not_draft(
    coordinator, member, caller: str
) -> None:
    task_id = create_task(coordinator).json()["id"]
    join(task_id, member)
    set_state(task_id, "active")
    user = {"coordinator": coordinator, "member": member}[caller]

    response = remove_participant(user, task_id, participant_id(task_id, member))

    assert response.status_code == 409
    assert response.json() == TASK_NOT_DRAFT
    assert Participant.objects.filter(task_id=task_id, user=member).exists()


@pytest.mark.django_db
def test_removing_a_participant_of_another_task_gives_participant_not_found(
    coordinator, member
) -> None:
    task_id = create_task(coordinator).json()["id"]
    other_id = create_task(coordinator).json()["id"]
    join(other_id, member)
    other_record = participant_id(other_id, member)

    for missing in (other_record, other_record + 1000):
        response = remove_participant(coordinator, task_id, missing)

        assert response.status_code == 404
        assert response.json() == PARTICIPANT_NOT_FOUND
    assert Participant.objects.filter(pk=other_record).exists()


@pytest.mark.django_db
def test_a_missing_participant_is_reported_before_the_task_state(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]
    set_state(task_id, "active")

    response = remove_participant(coordinator, task_id, participant_id(task_id, coordinator) + 1)

    assert response.status_code == 404
    assert response.json() == PARTICIPANT_NOT_FOUND


@pytest.mark.django_db
def test_removing_by_a_non_member_gives_task_not_found(coordinator, member, stranger) -> None:
    task_id = create_task(coordinator).json()["id"]
    join(task_id, member)

    response = remove_participant(stranger, task_id, participant_id(task_id, member))

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND
    assert Participant.objects.filter(task_id=task_id, user=member).exists()


# Issuing a new join code


@pytest.mark.django_db
def test_a_new_join_code_replaces_the_old_one(coordinator, member, stranger) -> None:
    created = create_task(coordinator).json()
    old_code = created["join_code"]

    response = new_join_code(coordinator, created["id"])

    assert response.status_code == 200
    new_code = response.json()["join_code"]
    assert response.json() == {"join_code": new_code}
    assert new_code != old_code
    assert client_for(coordinator).get(task_url(created["id"])).json()["join_code"] == new_code
    assert join_with_code(member, old_code).json() == JOIN_CODE_INVALID
    assert join_with_code(stranger, new_code).status_code == 200


@pytest.mark.django_db
def test_a_new_join_code_keeps_the_participants(coordinator, member) -> None:
    created = create_task(coordinator).json()
    join_with_code(member, created["join_code"])

    new_join_code(coordinator, created["id"])

    assert Participant.objects.filter(task_id=created["id"]).count() == 2


@pytest.mark.django_db
def test_a_new_join_code_by_a_participant_gives_not_coordinator(coordinator, member) -> None:
    created = create_task(coordinator).json()
    join(created["id"], member)

    response = new_join_code(member, created["id"])

    assert response.status_code == 403
    assert response.json() == NOT_COORDINATOR
    assert Task.objects.get().join_code == created["join_code"]


@pytest.mark.django_db
def test_a_new_join_code_by_a_non_member_gives_task_not_found(coordinator, stranger) -> None:
    task_id = create_task(coordinator).json()["id"]

    response = new_join_code(stranger, task_id)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_a_new_join_code_for_a_started_task_gives_task_not_draft(coordinator) -> None:
    created = create_task(coordinator).json()
    set_state(created["id"], "active")

    response = new_join_code(coordinator, created["id"])

    assert response.status_code == 409
    assert response.json() == TASK_NOT_DRAFT
    assert Task.objects.get().join_code == created["join_code"]
