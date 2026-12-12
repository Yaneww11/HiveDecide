"""Thesis Table 2.10 replayed through the public API: GCBIM with a second iteration.

E₁ coordinates and leads, E₂ and E₃ join by code. In iteration 1 everyone submits the
Table 2.3 weights and the leader picks E₁'s own ranking; in iteration 2 E₂ changes to
(0.4; 0.3; 0.3) and the leader accepts the group ranking and finishes. Only HTTP is used:
users register and log in, and nothing is read from or written to the models.
"""

from typing import Any

import pytest
from django.test import Client

AUTH_URL = "/api/v1/auth"
TASKS_URL = "/api/v1/tasks"
PASSWORD = "s3cret-pass-phrase"

# Thesis Table 2.1: a₁ … a₄ on price (min), quality and support (max).
TABLE_2_1 = {
    "alternatives": [{"name": "a1"}, {"name": "a2"}, {"name": "a3"}, {"name": "a4"}],
    "criteria": [
        {"name": "price", "direction": "min"},
        {"name": "quality", "direction": "max"},
        {"name": "support", "direction": "max"},
    ],
    "scores": [[30.0, 8.0, 5.0], [25.0, 6.0, 7.0], [20.0, 10.0, 5.0], [40.0, 9.0, 10.0]],
}
# Thesis Table 2.3: the direct weights (price; quality; support) of E₁, E₂ and E₃.
WEIGHTS = {"E1": (0.3, 0.2, 0.5), "E2": (0.7, 0.2, 0.1), "E3": (0.1, 0.4, 0.5)}
# Thesis Table 2.10: E₂'s weights in iteration 2.
E2_NEW_WEIGHTS = (0.4, 0.3, 0.3)

# Average agreement with the group ranking, by coefficient (Table 2.10).
AVERAGE_COEFFICIENT = {
    "spearman": {1: 0.67, 2: 0.93},
    "kendall": {1: 0.56, 2: 0.89},
}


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
@pytest.mark.parametrize("coefficient", ["spearman", "kendall"])
def test_gcbim_replays_table_2_10(coefficient: str) -> None:
    # 1. E₁ creates the task and puts Table 2.1; E₂ and E₃ join by code; E₁ starts.
    experts = {name: logged_in(f"{name.lower()}@x.bg", name) for name in WEIGHTS}
    e1, e2, e3 = experts["E1"], experts["E2"], experts["E3"]

    created = tasks_request(e1, "post", "", {"name": "Table 2.10", "group_method": "gcbim"}, 201)
    task_path = f"/{created['id']}"
    tasks_request(
        e1,
        "patch",
        task_path,
        {"aggregation": "borda", "agreement_coefficient": coefficient, "max_iterations": 3},
    )
    matrix = tasks_request(e1, "put", f"{task_path}/matrix", TABLE_2_1)
    alternative_ids = {item["name"]: item["id"] for item in matrix["alternatives"]}
    a1, a2, a3, a4 = (alternative_ids[name] for name in ("a1", "a2", "a3", "a4"))
    criterion_ids = {item["name"]: item["id"] for item in matrix["criteria"]}
    criteria = [criterion_ids[name] for name in ("price", "quality", "support")]
    for client in (e2, e3):
        tasks_request(client, "post", "/join", {"code": created["join_code"]})
    started = tasks_request(e1, "post", f"{task_path}/start")
    assert started["state"] == "active"

    participants = {
        item["display_name"]: item["id"]
        for item in tasks_request(e1, "get", f"{task_path}/participants")
    }

    def submit(name: str, weights: tuple[float, ...]) -> dict[str, Any]:
        body = weights_body(criteria, weights)
        return tasks_request(experts[name], "post", f"{task_path}/submission", body, 201)

    def view(name: str, number: int) -> dict[str, Any]:
        return tasks_request(experts[name], "get", f"{task_path}/iterations/{number}")

    def borda(group: dict[str, Any]) -> dict[int, float]:
        return {
            int(alternative): result["borda"] for alternative, result in group["results"].items()
        }

    def distances(leader_view: dict[str, Any]) -> dict[str, float]:
        return {item["name"]: item["distance"] for item in leader_view["submissions"]}

    # E₁'s own ranking (Table 2.6), which also becomes the final group ranking.
    e1_ranking = [[a4], [a3], [a2], [a1]]

    # 2. Iteration 1: everyone submits the Table 2.3 weights.
    e1_submission = submit("E1", WEIGHTS["E1"])
    submit("E2", WEIGHTS["E2"])
    submit("E3", WEIGHTS["E3"])

    leader = view("E1", 1)
    assert leader["state"] == "closed"
    group = leader["group"]
    assert borda(group) == {a1: 1.0, a2: 4.0, a3: 7.0, a4: 6.0}
    assert group["ranking"] == [[a3], [a4], [a2], [a1]]
    assert group["average_coefficient"] == pytest.approx(
        AVERAGE_COEFFICIENT[coefficient][1], abs=0.005
    )

    assert len(leader["submissions"]) == 3
    assert distances(leader) == {"E1": 1.0, "E2": 2.0, "E3": 1.0}
    assert {item["participant_id"] for item in leader["submissions"]} == set(participants.values())
    for item in leader["submissions"]:
        assert "weights" not in item
        assert "entered_weights" not in item

    for name, distance in (("E1", 1.0), ("E2", 2.0), ("E3", 1.0)):
        assert view(name, 1)["own_agreement"]["distance"] == distance

    # The leader picks their own ranking, a₄ ≻ a₃ ≻ a₂ ≻ a₁, and continues.
    assert e1_submission["ranking"] == e1_ranking
    tasks_request(
        e1,
        "post",
        f"{task_path}/iterations/1/leader-choice",
        {"source": "submission", "submission_id": e1_submission["id"], "decision": "continue"},
    )
    assert view("E1", 1)["state"] == "resolved"
    assert view("E2", 1)["chosen"] == {
        "source": "submission",
        "ranking": e1_ranking,
        "decision": "continue",
    }

    # 3. Iteration 2: E₂ tries (0.4; 0.3; 0.3), then submits it; E₁ and E₃ keep theirs.
    preview = tasks_request(
        e2, "post", f"{task_path}/preview", weights_body(criteria, E2_NEW_WEIGHTS)
    )
    assert {
        int(alternative): value for alternative, value in preview["individual_results"].items()
    } == {
        a1: pytest.approx(0.66, abs=0.005),
        a2: pytest.approx(0.71, abs=0.005),
        a3: pytest.approx(0.85, abs=0.005),
        a4: pytest.approx(0.77, abs=0.005),
    }
    assert preview["ranking"] == [[a3], [a4], [a2], [a1]]

    submit("E2", E2_NEW_WEIGHTS)
    submit("E1", WEIGHTS["E1"])
    submit("E3", WEIGHTS["E3"])

    leader = view("E1", 2)
    assert leader["state"] == "closed"
    group = leader["group"]
    assert borda(group) == {a1: 0.0, a2: 3.0, a3: 7.0, a4: 8.0}
    assert group["ranking"] == e1_ranking
    assert group["average_coefficient"] == pytest.approx(
        AVERAGE_COEFFICIENT[coefficient][2], abs=0.005
    )
    assert distances(leader) == {"E1": 0.0, "E2": 1.0, "E3": 0.0}

    finished = tasks_request(
        e1,
        "post",
        f"{task_path}/iterations/2/leader-choice",
        {"source": "group", "decision": "finish"},
    )
    assert finished["state"] == "finished"

    # 4. Every member sees the same final result.
    for client in experts.values():
        assert tasks_request(client, "get", f"{task_path}/result") == {
            "iteration": 2,
            "ranking": e1_ranking,
            "winners": [a4],
            "source": "group",
        }

    # 5. The history holds two resolved iterations.
    history = tasks_request(e2, "get", f"{task_path}/iterations")
    assert [(item["number"], item["state"]) for item in history] == [
        (1, "resolved"),
        (2, "resolved"),
    ]
