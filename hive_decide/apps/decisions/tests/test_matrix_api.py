"""Saving and reading the decision matrix through the HTTP client."""

from typing import Any

import pytest

from hive_decide.apps.decisions.models import Task
from hive_decide.apps.decisions.tests.helpers import (
    EMPTY_MATRIX,
    NOT_COORDINATOR,
    TASK_NOT_DRAFT,
    TASK_NOT_FOUND,
    client_for,
    create_task,
    join,
    task_url,
)


def matrix_url(task_id: int) -> str:
    return f"{task_url(task_id)}/matrix"


def put_matrix(user: Any, task_id: int, body: Any):
    return client_for(user).put(matrix_url(task_id), body, content_type="application/json")


LAPTOPS = {
    "alternatives": [{"name": "Atlas"}, {"name": "Borea"}, {"name": "Cirrus"}],
    "criteria": [
        {"name": "Price", "direction": "min"},
        {"name": "Battery", "direction": "max"},
    ],
    "scores": [[1200.0, 10.5], [None, 8.0], [950.0, None]],
}


def without_ids(matrix: dict[str, Any]) -> dict[str, Any]:
    return {
        "alternatives": [{"name": item["name"]} for item in matrix["alternatives"]],
        "criteria": [
            {"name": item["name"], "direction": item["direction"]} for item in matrix["criteria"]
        ],
        "scores": matrix["scores"],
    }


@pytest.mark.django_db
def test_put_returns_the_matrix_with_ids_and_the_task_view_shows_it(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]

    response = put_matrix(coordinator, task_id, LAPTOPS)

    assert response.status_code == 200
    saved = response.json()
    assert without_ids(saved) == LAPTOPS
    ids = [item["id"] for item in saved["alternatives"] + saved["criteria"]]
    assert all(isinstance(item_id, int) for item_id in ids)
    assert client_for(coordinator).get(task_url(task_id)).json()["matrix"] == saved


@pytest.mark.django_db
def test_a_participant_sees_the_saved_matrix_in_their_view(coordinator, member) -> None:
    task_id = create_task(coordinator).json()["id"]
    join(task_id, member)
    saved = put_matrix(coordinator, task_id, LAPTOPS).json()

    response = client_for(member).get(task_url(task_id))

    assert response.json()["matrix"] == saved


@pytest.mark.django_db
def test_a_second_put_replaces_the_whole_matrix_with_new_ids(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]
    first = put_matrix(coordinator, task_id, LAPTOPS).json()
    second_body = {
        "alternatives": [{"name": "Borea"}],
        "criteria": [{"name": "Weight", "direction": "min"}],
        "scores": [[1.4]],
    }

    second = put_matrix(coordinator, task_id, second_body).json()

    assert without_ids(second) == second_body
    assert second["alternatives"][0]["id"] not in {a["id"] for a in first["alternatives"]}
    assert client_for(coordinator).get(task_url(task_id)).json()["matrix"] == second


@pytest.mark.django_db
def test_put_of_an_empty_matrix_clears_it(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]
    put_matrix(coordinator, task_id, LAPTOPS)

    response = put_matrix(coordinator, task_id, EMPTY_MATRIX)

    assert response.status_code == 200
    assert response.json() == EMPTY_MATRIX
    assert client_for(coordinator).get(task_url(task_id)).json()["matrix"] == EMPTY_MATRIX


@pytest.mark.django_db
def test_schema_rules_give_validation_error_with_field_paths(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]
    body = {
        "alternatives": [{"name": "   "}, {"name": "x" * 101}, {"name": "Atlas"}],
        "criteria": [{"name": "Price", "direction": "up"}],
        "scores": [[0], [-1.5], [float("nan")]],
    }

    response = put_matrix(coordinator, task_id, body)

    assert response.status_code == 422
    assert response.json() == {
        "code": "validation_error",
        "detail": "The request body or parameters are invalid.",
        "errors": {
            "alternatives.0.name": ["String should have at least 1 character"],
            "alternatives.1.name": ["String should have at most 100 characters"],
            "criteria.0.direction": ["Input should be 'max' or 'min'"],
            "scores.0.0": ["Input should be greater than 0"],
            "scores.1.0": ["Input should be greater than 0"],
            "scores.2.0": ["Input should be a finite number"],
        },
    }
    assert client_for(coordinator).get(task_url(task_id)).json()["matrix"] == EMPTY_MATRIX


@pytest.mark.django_db
def test_an_infinity_literal_in_the_json_gives_validation_error(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]
    raw = (
        '{"alternatives": [{"name": "A"}], "criteria": [{"name": "C", "direction": "max"}],'
        ' "scores": [[Infinity]]}'
    )

    response = put_matrix(coordinator, task_id, raw)

    assert response.status_code == 422
    assert response.json()["errors"] == {"scores.0.0": ["Input should be a finite number"]}


@pytest.mark.django_db
@pytest.mark.parametrize("value", [True, "12"])
def test_a_score_that_is_not_a_json_number_gives_validation_error(coordinator, value: Any) -> None:
    task_id = create_task(coordinator).json()["id"]
    body = {**matrix_of(1, 1), "scores": [[value]]}

    response = put_matrix(coordinator, task_id, body)

    assert response.status_code == 422
    assert response.json()["errors"] == {"scores.0.0": ["Input should be a valid number"]}


@pytest.mark.django_db
def test_an_integer_score_is_accepted(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]

    response = put_matrix(coordinator, task_id, {**matrix_of(1, 1), "scores": [[7]]})

    assert response.json()["scores"] == [[7.0]]


@pytest.mark.django_db
def test_names_are_trimmed_and_may_be_100_characters(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]
    long_name = "x" * 100
    body = {
        "alternatives": [{"name": "  Atlas  "}],
        "criteria": [{"name": f" {long_name} ", "direction": "max"}],
        "scores": [[1]],
    }

    saved = put_matrix(coordinator, task_id, body).json()

    assert saved["alternatives"][0]["name"] == "Atlas"
    assert saved["criteria"][0]["name"] == long_name


def matrix_of(rows: int, columns: int) -> dict[str, Any]:
    """A full matrix of the given size with distinct names and positive scores."""
    return {
        "alternatives": [{"name": f"A{i}"} for i in range(rows)],
        "criteria": [{"name": f"C{j}", "direction": "max"} for j in range(columns)],
        "scores": [[float(i * columns + j + 1) for j in range(columns)] for i in range(rows)],
    }


MATRIX_TOO_LARGE = "A matrix may have at most 20 alternatives and 20 criteria."


@pytest.mark.django_db
def test_twenty_alternatives_and_twenty_criteria_are_allowed(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]

    response = put_matrix(coordinator, task_id, matrix_of(20, 20))

    assert response.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("rows", "columns", "field"), [(21, 1, "alternatives"), (1, 21, "criteria")]
)
def test_more_than_twenty_alternatives_or_criteria_gives_matrix_too_large(
    coordinator, rows: int, columns: int, field: str
) -> None:
    task_id = create_task(coordinator).json()["id"]

    response = put_matrix(coordinator, task_id, matrix_of(rows, columns))

    assert response.status_code == 422
    assert response.json() == {
        "code": "matrix_too_large",
        "detail": MATRIX_TOO_LARGE,
        "errors": {field: [MATRIX_TOO_LARGE]},
    }


MATRIX_SHAPE_INVALID = (
    "scores needs one row per alternative and one value per criterion in each row."
)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("scores", "field"),
    [
        ([[1.0, 2.0]], "scores"),
        ([[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]], "scores"),
        ([[1.0, 2.0], [3.0]], "scores.1"),
        ([[1.0, 2.0, 3.0], [3.0, 4.0]], "scores.0"),
    ],
)
def test_scores_not_matching_the_items_give_matrix_shape_invalid(
    coordinator, scores: list[list[float]], field: str
) -> None:
    task_id = create_task(coordinator).json()["id"]
    body = {**matrix_of(2, 2), "scores": scores}

    response = put_matrix(coordinator, task_id, body)

    assert response.status_code == 422
    assert response.json() == {
        "code": "matrix_shape_invalid",
        "detail": MATRIX_SHAPE_INVALID,
        "errors": {field: [MATRIX_SHAPE_INVALID]},
    }


NAME_DUPLICATE = "Alternative names, and criterion names, must be unique ignoring case."


@pytest.mark.django_db
def test_repeated_names_ignoring_case_give_name_duplicate_with_every_path(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]
    body = {
        "alternatives": [{"name": "Atlas"}, {"name": "Borea"}, {"name": " ATLAS "}],
        "criteria": [{"name": "price", "direction": "min"}, {"name": "Price", "direction": "max"}],
        "scores": [[1, 2], [3, 4], [5, 6]],
    }

    response = put_matrix(coordinator, task_id, body)

    assert response.status_code == 422
    assert response.json() == {
        "code": "name_duplicate",
        "detail": NAME_DUPLICATE,
        "errors": {
            "alternatives.0.name": [NAME_DUPLICATE],
            "alternatives.2.name": [NAME_DUPLICATE],
            "criteria.0.name": [NAME_DUPLICATE],
            "criteria.1.name": [NAME_DUPLICATE],
        },
    }


@pytest.mark.django_db
def test_an_alternative_may_share_its_name_with_a_criterion(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]
    body = {
        "alternatives": [{"name": "Speed"}],
        "criteria": [{"name": "speed", "direction": "max"}],
        "scores": [[1]],
    }

    response = put_matrix(coordinator, task_id, body)

    assert response.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "active"])
def test_put_by_a_non_member_gives_task_not_found(coordinator, stranger, state: str) -> None:
    task_id = create_task(coordinator).json()["id"]
    Task.objects.update(state=state)

    response = put_matrix(stranger, task_id, LAPTOPS)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_put_on_a_missing_task_gives_task_not_found(coordinator) -> None:
    response = put_matrix(coordinator, 999_999, LAPTOPS)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "active"])
def test_put_by_a_participant_gives_not_coordinator_before_matrix_rules(
    coordinator, member, state: str
) -> None:
    task_id = create_task(coordinator).json()["id"]
    join(task_id, member)
    Task.objects.update(state=state)

    response = put_matrix(member, task_id, matrix_of(21, 1))

    assert response.status_code == 403
    assert response.json() == NOT_COORDINATOR


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["active", "finished", "cancelled"])
def test_put_on_a_started_task_gives_task_not_draft_before_matrix_rules(
    coordinator, state: str
) -> None:
    task_id = create_task(coordinator).json()["id"]
    put_matrix(coordinator, task_id, LAPTOPS)
    Task.objects.update(state=state)

    response = put_matrix(coordinator, task_id, matrix_of(21, 1))

    assert response.status_code == 409
    assert response.json() == TASK_NOT_DRAFT
    matrix = client_for(coordinator).get(task_url(task_id)).json()["matrix"]
    assert without_ids(matrix) == LAPTOPS


@pytest.mark.django_db
def test_a_rejected_put_keeps_the_saved_matrix(coordinator) -> None:
    task_id = create_task(coordinator).json()["id"]
    saved = put_matrix(coordinator, task_id, LAPTOPS).json()

    put_matrix(coordinator, task_id, {**LAPTOPS, "scores": [[1.0, 2.0]]})

    assert client_for(coordinator).get(task_url(task_id)).json()["matrix"] == saved


# One fixed bound for every size: a query per row or cell would blow it at 20 x 20.
PUT_MAX_QUERIES = 13
GET_MAX_QUERIES = 6


@pytest.mark.django_db
@pytest.mark.parametrize("size", [1, 20])
def test_put_and_read_take_a_fixed_number_of_queries(
    coordinator, django_assert_max_num_queries, size: int
) -> None:
    task_id = create_task(coordinator).json()["id"]
    put_matrix(coordinator, task_id, matrix_of(size, size))
    client = client_for(coordinator)

    with django_assert_max_num_queries(PUT_MAX_QUERIES):
        response = put_matrix(coordinator, task_id, matrix_of(size, size))
    assert response.status_code == 200
    with django_assert_max_num_queries(GET_MAX_QUERIES):
        response = client.get(task_url(task_id))
    assert len(response.json()["matrix"]["scores"]) == size
