"""Thesis Table 2.11 replayed through the public API, from registration to the result.

BIMBee1 with Borda, t = 1, q = 1 and H = 3. The coordinator runs the task without
joining it and watches through the observer view; E1, E2 and E3 join by code and
submit the weights of Table 2.3 unchanged in every iteration. Only HTTP is used: no
model reads or writes and no shared test helpers.
"""

from typing import Any

import pytest
from django.test import Client

AUTH_URL = "/api/v1/auth"
TASKS_URL = "/api/v1/tasks"
PASSWORD = "s3cret-pass-phrase"

# Thesis Table 2.1: a1 … a4 on price (min), quality and support (max).
TABLE_2_1 = {
    "alternatives": [{"name": "a1"}, {"name": "a2"}, {"name": "a3"}, {"name": "a4"}],
    "criteria": [
        {"name": "price", "direction": "min"},
        {"name": "quality", "direction": "max"},
        {"name": "support", "direction": "max"},
    ],
    "scores": [[30.0, 8.0, 5.0], [25.0, 6.0, 7.0], [20.0, 10.0, 5.0], [40.0, 9.0, 10.0]],
}
# Thesis Table 2.3: the direct weights (price; quality; support) of E1, E2 and E3.
WEIGHTS = {"E1": (0.3, 0.2, 0.5), "E2": (0.7, 0.2, 0.1), "E3": (0.1, 0.4, 0.5)}


def logged_in(email: str, name: str) -> Client:
    """Register a user and return a client carrying their bearer token."""
    body = {"email": email, "display_name": name, "password": PASSWORD}
    registered = Client().post(f"{AUTH_URL}/register", body, content_type="application/json")
    assert registered.status_code == 201
    credentials = {"email": email, "password": PASSWORD}
    token = Client().post(f"{AUTH_URL}/token", credentials, content_type="application/json")
    assert token.status_code == 200
    return Client(headers={"Authorization": f"Bearer {token.json()['access']}"})


def tasks_request(
    client: Client, method: str, path: str, body: Any = None, status: int = 200
) -> Any:
    """Send a JSON request under /tasks, check its status and return the decoded body."""
    response = getattr(client, method)(f"{TASKS_URL}{path}", body, content_type="application/json")
    assert response.status_code == status, response.content
    return response.json() if response.content else None


def weights_body(criteria: list[int], weights: tuple[float, ...]) -> dict[str, Any]:
    return {
        "method": "direct",
        "weights": {
            str(criterion): weight for criterion, weight in zip(criteria, weights, strict=True)
        },
    }


@pytest.mark.django_db
def test_table_2_11_through_the_api() -> None:
    # 1. The coordinator sets up the task without joining it; E1, E2 and E3 join by code.
    coordinator = logged_in("coordinator@x.bg", "Coordinator")
    created = tasks_request(
        coordinator, "post", "", {"name": "Table 2.11", "group_method": "bimbee1"}, 201
    )
    task_path = f"/{created['id']}"
    settings = {"aggregation": "borda", "t": 1, "q": 1, "max_iterations": 3}
    tasks_request(coordinator, "patch", task_path, settings)
    matrix = tasks_request(coordinator, "put", f"{task_path}/matrix", TABLE_2_1)
    alternative_ids = {item["name"]: item["id"] for item in matrix["alternatives"]}
    a1, a2, a3, a4 = (alternative_ids[name] for name in ("a1", "a2", "a3", "a4"))
    criterion_ids = {item["name"]: item["id"] for item in matrix["criteria"]}
    criteria = [criterion_ids[name] for name in ("price", "quality", "support")]

    experts = {name: logged_in(f"{name.lower()}@x.bg", name) for name in WEIGHTS}
    for expert in experts.values():
        tasks_request(expert, "post", "/join", {"code": created["join_code"]})
    started = tasks_request(coordinator, "post", f"{task_path}/start")
    assert started["state"] == "active"
    assert started["is_participant"] is False

    def submit(name: str) -> dict[str, Any]:
        body = weights_body(criteria, WEIGHTS[name])
        return tasks_request(experts[name], "post", f"{task_path}/submission", body, 201)

    participants = tasks_request(coordinator, "get", f"{task_path}/participants")
    submitted_by = [
        {"participant_id": participant["id"], "name": participant["display_name"]}
        for participant in participants
    ]
    assert [item["name"] for item in submitted_by] == ["E1", "E2", "E3"]

    # 2. Table 2.11: A(h), the Borda totals B(h), the group ranking and who goes.
    # E1 = E3 = (a4, a3, a2, a1) and E2 = (a3, a2, a1, a4) (Table 2.6), so E2 ranks
    # a4 last in every iteration.
    table = [
        {
            "active": [a1, a2, a3, a4],
            "borda": {a1: 1.0, a2: 4.0, a3: 7.0, a4: 6.0},
            "ranking": [[a3], [a4], [a2], [a1]],
            "eliminated": [a1],
            "own": {
                "E1": [[a4], [a3], [a2], [a1]],
                "E2": [[a3], [a2], [a1], [a4]],
                "E3": [[a4], [a3], [a2], [a1]],
            },
        },
        {
            "active": [a2, a3, a4],
            "borda": {a2: 1.0, a3: 4.0, a4: 4.0},
            "ranking": [[a3, a4], [a2]],
            "eliminated": [a2],
            "own": {"E1": [[a4], [a3], [a2]], "E2": [[a3], [a2], [a4]], "E3": [[a4], [a3], [a2]]},
        },
        {
            "active": [a3, a4],
            "borda": {a3: 1.0, a4: 2.0},
            "ranking": [[a4], [a3]],
            "eliminated": [a3],
            "own": {"E1": [[a4], [a3]], "E2": [[a3], [a4]], "E3": [[a4], [a3]]},
        },
    ]
    for number, row in enumerate(table, start=1):
        own = {name: submit(name)["ranking"] for name in WEIGHTS}
        assert own == row["own"]

        group = {
            "results": {
                str(alternative): {"borda": borda, "copeland": None}
                for alternative, borda in row["borda"].items()
            },
            "ranking": row["ranking"],
        }
        shared = {
            "number": number,
            "state": "resolved",
            "active_alternatives": row["active"],
            "submitted_count": 3,
            "participant_count": 3,
            "group": group,
            "elimination": {"boundary": 1.0, "eliminated": row["eliminated"]},
            "chosen": None,
        }

        # The average agreement is not part of Table 2.11, so it is left out of the comparison.
        observed = tasks_request(coordinator, "get", f"{task_path}/iterations/{number}")
        assert observed.pop("closed_at") is not None
        observed["group"].pop("average_coefficient")
        assert observed == {**shared, "submitted_by": submitted_by}

        for name, expert in experts.items():
            viewed = tasks_request(expert, "get", f"{task_path}/iterations/{number}")
            assert viewed.pop("closed_at") is not None
            viewed["group"].pop("average_coefficient")
            assert viewed.pop("own_submission")["ranking"] == row["own"][name]
            assert viewed.pop("own_agreement") is not None
            assert viewed == shared

    # 3. a4 alone is left: the task finishes after iteration 3.
    assert tasks_request(coordinator, "get", task_path)["state"] == "finished"
    history = tasks_request(experts["E1"], "get", f"{task_path}/iterations")
    assert [(item["number"], item["state"]) for item in history] == [
        (1, "resolved"),
        (2, "resolved"),
        (3, "resolved"),
    ]

    # 4. The same final result for the coordinator and for a ЛВР.
    for client in (coordinator, experts["E2"]):
        result = tasks_request(client, "get", f"{task_path}/result")
        assert result == {"iteration": 3, "ranking": [[a4]], "winners": [a4], "source": None}
