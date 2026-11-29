"""Task create, list, read, edit and delete through the HTTP client."""

from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import Client
from ninja_jwt.tokens import AccessToken

from hive_decide.apps.decisions import services
from hive_decide.apps.decisions.models import Alternative, Criterion, Participant, Score, Task

User = get_user_model()

TASKS_URL = "/api/v1/tasks"
EMPTY_MATRIX = {"alternatives": [], "criteria": [], "scores": []}


def make_user(email: str) -> Any:
    return User.objects.create_user(email, email.split("@")[0], "s3cret-pass-phrase")


def client_for(user: Any) -> Client:
    return Client(headers={"Authorization": f"Bearer {AccessToken.for_user(user)}"})


def create_task(user: Any, **payload: Any):
    body = {"name": "Choose a laptop", "group_method": "gcbim", **payload}
    return client_for(user).post(TASKS_URL, body, content_type="application/json")


@pytest.fixture
def coordinator() -> Any:
    return make_user("coordinator@x.bg")


@pytest.mark.django_db
def test_create_gcbim_task_returns_the_coordinator_view_with_defaults(coordinator) -> None:
    response = create_task(coordinator, name="  Choose a laptop  ")

    assert response.status_code == 201
    body = response.json()
    task = Task.objects.get()
    assert body == {
        "id": task.id,
        "name": "Choose a laptop",
        "state": "draft",
        "group_method": "gcbim",
        "individual_method": "wsm",
        "aggregation": "borda",
        "agreement_coefficient": "spearman",
        "max_iterations": 5,
        "t": None,
        "q": None,
        "join_code": task.join_code,
        "created_at": body["created_at"],
        "is_participant": True,
        "matrix": EMPTY_MATRIX,
    }
    assert task.coordinator == coordinator
    assert Participant.objects.filter(task=task, user=coordinator).exists()


@pytest.mark.django_db
def test_create_bimbee1_task_sets_t_and_q_to_one_and_adds_no_participant(coordinator) -> None:
    response = create_task(coordinator, group_method="bimbee1")

    assert response.status_code == 201
    body = response.json()
    assert (body["group_method"], body["t"], body["q"]) == ("bimbee1", 1, 1)
    assert body["is_participant"] is False
    assert not Participant.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["", "   "])
def test_create_with_a_blank_name_gives_name_invalid(coordinator, name: str) -> None:
    response = create_task(coordinator, name=name)

    assert response.status_code == 422
    assert response.json() == {
        "code": "name_invalid",
        "detail": "The name must not be blank.",
        "errors": {"name": ["The name must not be blank."]},
    }
    assert not Task.objects.exists()


@pytest.mark.django_db
def test_create_with_an_unknown_group_method_and_a_long_name_gives_validation_error(
    coordinator,
) -> None:
    response = create_task(coordinator, name="x" * 201, group_method="majority")

    assert response.status_code == 422
    assert response.json() == {
        "code": "validation_error",
        "detail": "The request body or parameters are invalid.",
        "errors": {
            "name": ["String should have at most 200 characters"],
            "group_method": ["Input should be 'gcbim' or 'bimbee1'"],
        },
    }
    assert not Task.objects.exists()


@pytest.mark.django_db
def test_create_without_a_token_gives_not_authenticated() -> None:
    response = Client().post(
        TASKS_URL, {"name": "x", "group_method": "gcbim"}, content_type="application/json"
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": "not_authenticated",
        "detail": "A valid access token is required.",
        "errors": {},
    }


@pytest.mark.django_db
def test_join_codes_are_eight_characters_from_the_unambiguous_alphabet(coordinator) -> None:
    codes = {create_task(coordinator).json()["join_code"] for _ in range(20)}

    assert len(codes) == 20
    for code in codes:
        assert len(code) == 8
        assert set(code) <= set("ABCDEFGHJKMNPQRSTVWXYZ23456789")


@pytest.mark.django_db
def test_a_join_code_clash_is_retried_with_a_new_code(coordinator, monkeypatch) -> None:
    taken = create_task(coordinator).json()["join_code"]
    # The first eight draws repeat the taken code, the next eight spell a fresh one.
    draws = iter(taken + "ABCDEFGH")
    monkeypatch.setattr(services.secrets, "choice", lambda alphabet: next(draws))

    response = create_task(coordinator)

    assert response.status_code == 201
    assert response.json()["join_code"] == "ABCDEFGH"
    assert Task.objects.count() == 2


@pytest.mark.django_db
def test_join_code_generation_gives_up_after_repeated_clashes(coordinator, monkeypatch) -> None:
    taken = create_task(coordinator).json()["join_code"]
    monkeypatch.setattr(services.secrets, "choice", lambda alphabet: taken[0])
    Task.objects.update(join_code=taken[0] * 8)

    with pytest.raises(IntegrityError):
        create_task(coordinator)
    assert Task.objects.count() == 1


def task_url(task_id: int) -> str:
    return f"{TASKS_URL}/{task_id}"


@pytest.fixture
def member() -> Any:
    return make_user("member@x.bg")


@pytest.fixture
def stranger() -> Any:
    return make_user("stranger@x.bg")


def join(task_id: int, user: Any) -> None:
    # Joining by code is the participants ticket; the record is all membership needs.
    Participant.objects.create(task_id=task_id, user=user)


@pytest.mark.django_db
def test_list_shows_the_callers_tasks_newest_first_with_their_role(coordinator, stranger) -> None:
    own = create_task(coordinator, name="Own").json()
    joined = create_task(stranger, name="Joined").json()
    join(joined["id"], coordinator)
    create_task(stranger, name="Not mine")
    both = create_task(coordinator, name="Both", group_method="bimbee1").json()
    join(both["id"], coordinator)

    response = client_for(coordinator).get(TASKS_URL)

    assert response.status_code == 200
    assert response.json() == [
        {
            "id": task["id"],
            "name": task["name"],
            "state": "draft",
            "group_method": task["group_method"],
            "role": role,
            "created_at": task["created_at"],
        }
        for task, role in [(both, "coordinator"), (joined, "participant"), (own, "coordinator")]
    ]


@pytest.mark.django_db
def test_list_is_empty_for_a_user_with_no_tasks(coordinator, stranger) -> None:
    create_task(coordinator)

    response = client_for(stranger).get(TASKS_URL)

    assert response.status_code == 200
    assert response.json() == []


TASK_NOT_FOUND = {
    "code": "task_not_found",
    "detail": "No such task, or you are not a member of it.",
    "errors": {},
}


@pytest.mark.django_db
def test_read_gives_the_coordinator_view_to_the_coordinator(coordinator) -> None:
    created = create_task(coordinator).json()

    response = client_for(coordinator).get(task_url(created["id"]))

    assert response.status_code == 200
    assert response.json() == created


@pytest.mark.django_db
def test_read_gives_a_participant_the_view_without_join_code(coordinator, member) -> None:
    created = create_task(coordinator).json()
    join(created["id"], member)

    response = client_for(member).get(task_url(created["id"]))

    assert response.status_code == 200
    expected = {k: v for k, v in created.items() if k not in {"join_code", "is_participant"}}
    assert response.json() == expected


@pytest.mark.django_db
def test_read_tells_a_bimbee1_coordinator_whether_they_joined(coordinator) -> None:
    created = create_task(coordinator, group_method="bimbee1").json()
    join(created["id"], coordinator)

    response = client_for(coordinator).get(task_url(created["id"]))

    assert response.json()["is_participant"] is True
    assert "join_code" in response.json()


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "active"])
def test_read_by_a_non_member_gives_task_not_found(coordinator, stranger, state: str) -> None:
    created = create_task(coordinator).json()
    Task.objects.update(state=state)

    response = client_for(stranger).get(task_url(created["id"]))

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_read_of_a_missing_task_gives_task_not_found(coordinator) -> None:
    response = client_for(coordinator).get(task_url(999_999))

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


NOT_COORDINATOR = {
    "code": "not_coordinator",
    "detail": "Only the coordinator of the task may do this.",
    "errors": {},
}
TASK_NOT_DRAFT = {
    "code": "task_not_draft",
    "detail": "The task has started and can no longer be changed.",
    "errors": {},
}
BIMBEE1_PARAMS_ONLY = {
    "code": "bimbee1_params_only",
    "detail": "t and q apply only to BIMBee1 tasks.",
    "errors": {
        "t": ["t and q apply only to BIMBee1 tasks."],
        "q": ["t and q apply only to BIMBee1 tasks."],
    },
}


def patch_task(user: Any, task_id: int, **payload: Any):
    return client_for(user).patch(task_url(task_id), payload, content_type="application/json")


@pytest.mark.django_db
def test_patch_changes_only_the_given_fields(coordinator) -> None:
    created = create_task(coordinator).json()

    response = patch_task(
        coordinator,
        created["id"],
        name=" Choose a phone ",
        aggregation="copeland",
        agreement_coefficient="kendall",
        max_iterations=3,
    )

    assert response.status_code == 200
    assert response.json() == {
        **created,
        "name": "Choose a phone",
        "aggregation": "copeland",
        "agreement_coefficient": "kendall",
        "max_iterations": 3,
    }
    assert client_for(coordinator).get(task_url(created["id"])).json() == response.json()


@pytest.mark.django_db
def test_patch_with_an_empty_body_changes_nothing(coordinator) -> None:
    created = create_task(coordinator).json()

    response = patch_task(coordinator, created["id"])

    assert response.status_code == 200
    assert response.json() == created


@pytest.mark.django_db
def test_patch_with_a_blank_name_gives_name_invalid(coordinator) -> None:
    created = create_task(coordinator).json()

    response = patch_task(coordinator, created["id"], name="  ")

    assert response.status_code == 422
    assert response.json() == {
        "code": "name_invalid",
        "detail": "The name must not be blank.",
        "errors": {"name": ["The name must not be blank."]},
    }
    assert Task.objects.get().name == "Choose a laptop"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"max_iterations": 0}, "Input should be greater than or equal to 1"),
        ({"t": 0}, "Input should be greater than or equal to 1"),
        ({"q": -1}, "Input should be greater than or equal to 1"),
        ({"max_iterations": None}, "Input should be a valid integer"),
        ({"t": None}, "Input should be a valid integer"),
    ],
)
def test_patch_with_a_parameter_below_one_or_null_gives_validation_error(
    coordinator, payload: dict[str, Any], message: str
) -> None:
    created = create_task(coordinator, group_method="bimbee1").json()

    response = patch_task(coordinator, created["id"], **payload)

    assert response.status_code == 422
    assert response.json() == {
        "code": "validation_error",
        "detail": "The request body or parameters are invalid.",
        "errors": {field: [message] for field in payload},
    }


@pytest.mark.django_db
def test_patch_to_bimbee1_sets_t_and_q_to_one_and_removes_the_coordinators_record(
    coordinator,
) -> None:
    created = create_task(coordinator).json()

    response = patch_task(coordinator, created["id"], group_method="bimbee1")

    assert response.status_code == 200
    body = response.json()
    assert (body["group_method"], body["t"], body["q"], body["is_participant"]) == (
        "bimbee1",
        1,
        1,
        False,
    )
    assert not Participant.objects.exists()


@pytest.mark.django_db
def test_patch_to_bimbee1_keeps_the_given_t_and_q_and_other_participants(
    coordinator, member
) -> None:
    created = create_task(coordinator).json()
    join(created["id"], member)

    response = patch_task(coordinator, created["id"], group_method="bimbee1", t=2, q=3)

    assert (response.json()["t"], response.json()["q"]) == (2, 3)
    assert list(Participant.objects.values_list("user", flat=True)) == [member.id]


@pytest.mark.django_db
def test_patch_of_a_bimbee1_task_changes_t_and_keeps_q_and_the_joined_coordinator(
    coordinator,
) -> None:
    created = create_task(coordinator, group_method="bimbee1").json()
    join(created["id"], coordinator)

    response = patch_task(coordinator, created["id"], group_method="bimbee1", t=4)

    assert response.status_code == 200
    assert (response.json()["t"], response.json()["q"]) == (4, 1)
    assert response.json()["is_participant"] is True


@pytest.mark.django_db
def test_patch_to_gcbim_clears_t_and_q_and_adds_the_coordinators_record(coordinator) -> None:
    created = create_task(coordinator, group_method="bimbee1").json()
    patch_task(coordinator, created["id"], t=3, q=2)

    response = patch_task(coordinator, created["id"], group_method="gcbim")

    assert response.status_code == 200
    body = response.json()
    assert (body["group_method"], body["t"], body["q"], body["is_participant"]) == (
        "gcbim",
        None,
        None,
        True,
    )
    assert Participant.objects.filter(user=coordinator).count() == 1


@pytest.mark.django_db
def test_patch_to_gcbim_keeps_a_coordinator_who_already_joined(coordinator) -> None:
    created = create_task(coordinator, group_method="bimbee1").json()
    join(created["id"], coordinator)

    response = patch_task(coordinator, created["id"], group_method="gcbim")

    assert response.status_code == 200
    assert Participant.objects.filter(user=coordinator).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("group_method", "payload"),
    [
        ("gcbim", {"t": 2, "q": 2}),
        ("bimbee1", {"group_method": "gcbim", "t": 2, "q": 2}),
    ],
)
def test_patch_with_t_or_q_under_gcbim_gives_bimbee1_params_only(
    coordinator, group_method: str, payload: dict[str, Any]
) -> None:
    created = create_task(coordinator, group_method=group_method).json()

    response = patch_task(coordinator, created["id"], **payload)

    assert response.status_code == 422
    assert response.json() == BIMBEE1_PARAMS_ONLY
    assert Task.objects.get().group_method == group_method


@pytest.mark.django_db
def test_patch_with_only_t_under_gcbim_names_only_t(coordinator) -> None:
    created = create_task(coordinator).json()

    response = patch_task(coordinator, created["id"], t=2)

    assert response.status_code == 422
    assert response.json()["errors"] == {"t": ["t and q apply only to BIMBee1 tasks."]}


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "active"])
def test_patch_by_a_non_member_gives_task_not_found(coordinator, stranger, state: str) -> None:
    created = create_task(coordinator).json()
    Task.objects.update(state=state)

    response = patch_task(stranger, created["id"], name="Mine now")

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "active"])
def test_patch_by_a_participant_gives_not_coordinator(coordinator, member, state: str) -> None:
    created = create_task(coordinator).json()
    join(created["id"], member)
    Task.objects.update(state=state)

    response = patch_task(member, created["id"], name="  ")

    assert response.status_code == 403
    assert response.json() == NOT_COORDINATOR


@pytest.mark.django_db
def test_patch_of_an_active_task_gives_task_not_draft_before_input_rules(coordinator) -> None:
    created = create_task(coordinator).json()
    Task.objects.update(state="active")

    response = patch_task(coordinator, created["id"], name="  ", t=2)

    assert response.status_code == 409
    assert response.json() == TASK_NOT_DRAFT
    assert Task.objects.get().name == "Choose a laptop"


@pytest.mark.django_db
def test_delete_removes_the_draft_with_its_matrix_and_participants(coordinator, member) -> None:
    created = create_task(coordinator).json()
    join(created["id"], member)
    # Filled directly: the matrix endpoint is a later ticket.
    alternative = Alternative.objects.create(task_id=created["id"], name="A", position=0)
    criterion = Criterion.objects.create(
        task_id=created["id"], name="Price", direction="min", position=0
    )
    Score.objects.create(alternative=alternative, criterion=criterion, value=1.0)

    response = client_for(coordinator).delete(task_url(created["id"]))

    assert response.status_code == 204
    assert response.content == b""
    assert not Task.objects.exists()
    assert not Participant.objects.exists()
    assert not Alternative.objects.exists()
    assert not Criterion.objects.exists()
    assert not Score.objects.exists()
    assert client_for(member).get(TASKS_URL).json() == []


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "active"])
def test_delete_by_a_non_member_gives_task_not_found(coordinator, stranger, state: str) -> None:
    created = create_task(coordinator).json()
    Task.objects.update(state=state)

    response = client_for(stranger).delete(task_url(created["id"]))

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND
    assert Task.objects.exists()


@pytest.mark.django_db
def test_delete_by_a_participant_gives_not_coordinator(coordinator, member) -> None:
    created = create_task(coordinator).json()
    join(created["id"], member)

    response = client_for(member).delete(task_url(created["id"]))

    assert response.status_code == 403
    assert response.json() == NOT_COORDINATOR
    assert Task.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["active", "finished", "cancelled"])
def test_delete_of_a_started_task_gives_task_not_draft(coordinator, state: str) -> None:
    created = create_task(coordinator).json()
    Task.objects.update(state=state)

    response = client_for(coordinator).delete(task_url(created["id"]))

    assert response.status_code == 409
    assert response.json() == TASK_NOT_DRAFT
    assert Task.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["patch", "delete"])
def test_changing_a_missing_task_gives_task_not_found(coordinator, method: str) -> None:
    response = getattr(client_for(coordinator), method)(
        task_url(999_999), {}, content_type="application/json"
    )

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND
