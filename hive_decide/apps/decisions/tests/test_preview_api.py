"""Previewing a ranking with trial weights through the HTTP client."""

from typing import Any

import pytest

from hive_decide.apps.decisions.models import (
    Alternative,
    Iteration,
    IterationState,
    Participant,
    Submission,
)
from hive_decide.apps.decisions.tests.helpers import (
    BAD_WEIGHTS,
    ITERATION_NOT_OPEN,
    NOT_PARTICIPANT,
    TASK_NOT_ACTIVE,
    TASK_NOT_FOUND,
    THESIS_MATRIX,
    THESIS_WEIGHTS,
    ahp,
    close_current_iteration,
    direct,
    invalid_input,
    matrix_with_criteria,
    post_weights,
    set_state,
    started_task,
)


def preview(user: Any, task_id: int, body: Any):
    return post_weights(user, task_id, "preview", body)


@pytest.mark.django_db
def test_direct_weights_rank_the_alternatives(coordinator, member) -> None:
    task = started_task(coordinator, member, THESIS_MATRIX)
    a1, a2, a3, a4 = task["alternatives"]
    price, quality, support = task["criteria"]

    # E1's weights of Table 2.3, (0.3; 0.2; 0.5), entered unnormalised as 3 : 2 : 5.
    response = preview(member, task["id"], direct(task, (3, 2, 5)))

    # Thesis Table 2.3, E1: S1 … S4 rounded to two decimals, and P1.
    assert response.status_code == 200
    assert response.json() == {
        "weights": {
            str(price): pytest.approx(0.3),
            str(quality): pytest.approx(0.2),
            str(support): pytest.approx(0.5),
        },
        "cr": None,
        "consistent": True,
        "individual_results": {
            str(a1): pytest.approx(0.61, abs=0.005),
            str(a2): pytest.approx(0.71, abs=0.005),
            str(a3): pytest.approx(0.75, abs=0.005),
            str(a4): pytest.approx(0.83, abs=0.005),
        },
        "ranking": [[a4], [a3], [a2], [a1]],
    }


@pytest.mark.django_db
def test_an_ahp_value_close_to_one_third_is_snapped_to_it(coordinator, member) -> None:
    task = started_task(coordinator, member)
    atlas, borea, cirrus = task["alternatives"]
    price, battery = task["criteria"]
    comparisons = [{"first": price, "second": battery, "value": 0.333333}]

    response = preview(member, task["id"], {"method": "ahp", "comparisons": comparisons})

    # Exactly 1/3 gives 1/4 and 3/4; 0.333333 itself would miss by about 2e-7.
    assert response.status_code == 200
    body = response.json()
    assert body["weights"] == {
        str(price): pytest.approx(0.25, abs=1e-12),
        str(battery): pytest.approx(0.75, abs=1e-12),
    }
    assert body["cr"] == 0.0
    assert body["consistent"] is True
    assert body["ranking"] == [[atlas], [borea], [cirrus]]


SAATY_ONLY = ["Must be one of Saaty's values 1 to 9 or 1/2 to 1/9."]


@pytest.mark.django_db
@pytest.mark.parametrize("value", [0.3, 10.0, 0.33])
def test_an_ahp_value_off_the_saaty_scale_is_rejected(coordinator, member, value) -> None:
    task = started_task(coordinator, member)
    price, battery = task["criteria"]

    response = preview(member, task["id"], ahp((price, battery, value)))

    assert response.status_code == 422
    assert response.json() == invalid_input({"comparisons.0.value": SAATY_ONLY})


@pytest.mark.django_db
def test_inconsistent_ahp_comparisons_still_preview_but_are_marked(coordinator, member) -> None:
    task = started_task(coordinator, member, matrix_with_criteria(3))
    first, second, third = task["criteria"]

    # Intransitive: first > second > third > first, each by 5.
    response = preview(
        member, task["id"], ahp((first, second, 5), (first, third, 1 / 5), (second, third, 5))
    )

    assert response.status_code == 200
    body = response.json()
    assert body["cr"] > 0.10
    assert body["consistent"] is False
    assert sum(body["weights"].values()) == pytest.approx(1.0)


@pytest.mark.django_db
def test_consistent_ahp_comparisons_of_the_thesis_give_their_cr(coordinator, member) -> None:
    task = started_task(coordinator, member, matrix_with_criteria(3))
    price, quality, support = task["criteria"]

    # Thesis §2.3, E1: v12 = 2, v31 = 2, v32 = 3.
    response = preview(
        member,
        task["id"],
        ahp((price, quality, 2), (price, support, 0.5), (quality, support, 1 / 3)),
    )

    body = response.json()
    assert body["weights"] == pytest.approx(
        {str(price): 0.30, str(quality): 0.16, str(support): 0.54}, abs=0.005
    )
    assert body["cr"] == pytest.approx(0.009, abs=0.0005)
    assert body["consistent"] is True


@pytest.mark.django_db
def test_a_single_criterion_takes_an_empty_comparison_list(coordinator, member) -> None:
    task = started_task(coordinator, member, matrix_with_criteria(1))
    (criterion,) = task["criteria"]

    response = preview(member, task["id"], ahp())

    assert response.status_code == 200
    assert response.json()["weights"] == {str(criterion): 1.0}
    assert response.json()["cr"] == 0.0


@pytest.mark.django_db
def test_ahp_with_more_than_ten_criteria_is_refused(coordinator, member) -> None:
    task = started_task(coordinator, member, matrix_with_criteria(11))

    # Even without comparisons: only direct weights can help.
    response = preview(member, task["id"], {"method": "ahp"})

    assert response.status_code == 422
    assert response.json() == {
        "code": "ahp_too_many_criteria",
        "detail": "AHP allows at most 10 criteria; use direct weights.",
        "errors": {},
    }


@pytest.mark.django_db
def test_ten_criteria_are_allowed_for_ahp(coordinator, member) -> None:
    task = started_task(coordinator, member, matrix_with_criteria(10))
    criteria = task["criteria"]
    pairs = [(first, second, 1) for i, first in enumerate(criteria) for second in criteria[i + 1 :]]

    response = preview(member, task["id"], ahp(*pairs))

    assert response.status_code == 200
    assert response.json()["cr"] == pytest.approx(0.0, abs=1e-9)


@pytest.mark.django_db
def test_wrong_ahp_pairs_are_reported_by_path(coordinator, member) -> None:
    task = started_task(coordinator, member, matrix_with_criteria(3))
    first, second, third = task["criteria"]

    response = preview(
        member,
        task["id"],
        # Reversed pair, a repeated pair and an unknown id; first-third is missing.
        ahp((second, first, 2), (second, third, 2), (second, third, 3), (first, 999_999, 2)),
    )

    assert response.status_code == 422
    assert response.json() == invalid_input(
        {
            "comparisons.0": [
                "Not a pair of this task's criteria with first before second in position order."
            ],
            "comparisons.2": ["This pair is given more than once."],
            "comparisons.3": [
                "Not a pair of this task's criteria with first before second in position order."
            ],
            "comparisons": [
                f"Missing the comparison of {first} with {second}.",
                f"Missing the comparison of {first} with {third}.",
            ],
        }
    )


@pytest.mark.django_db
def test_wrong_direct_weights_are_reported_by_path(coordinator, member) -> None:
    task = started_task(coordinator, member)
    price, battery = task["criteria"]

    response = preview(
        member, task["id"], {"method": "direct", "weights": {str(price): 1, "999999": 1}}
    )

    assert response.status_code == 422
    assert response.json() == invalid_input(
        {
            "weights.999999": ["Not a criterion of this task."],
            f"weights.{battery}": ["Missing weight of this criterion."],
        }
    )


@pytest.mark.django_db
def test_direct_weights_that_are_all_zero_are_rejected(coordinator, member) -> None:
    task = started_task(coordinator, member)
    price, battery = task["criteria"]

    response = preview(
        member, task["id"], {"method": "direct", "weights": {str(price): 0, str(battery): 0.0}}
    )

    assert response.status_code == 422
    assert response.json() == invalid_input({"weights": ["The weights must not all be zero."]})


@pytest.mark.django_db
def test_a_zero_direct_weight_is_allowed(coordinator, member) -> None:
    task = started_task(coordinator, member)
    price, battery = task["criteria"]

    response = preview(
        member, task["id"], {"method": "direct", "weights": {str(price): 0, str(battery): 2}}
    )

    assert response.json()["weights"] == {str(price): 0.0, str(battery): 1.0}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("body", "path"),
    [
        ({"method": "direct", "weights": {"1": -1}}, "weights.1"),
        ({"method": "direct", "weights": {"1": "3"}}, "weights.1"),
        ({"method": "ahp", "comparisons": [{"first": 1, "second": 2}]}, "comparisons.0.value"),
        (
            {"method": "ahp", "comparisons": [{"first": 1, "second": 2, "value": 0}]},
            "comparisons.0.value",
        ),
        ({"method": "rank"}, "method"),
    ],
)
def test_malformed_weights_are_rejected_by_the_schema(coordinator, member, body, path) -> None:
    task = started_task(coordinator, member)

    response = preview(member, task["id"], body)

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert list(response.json()["errors"]) == [path]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("body", "errors"),
    [
        ({"method": "direct"}, {"weights": ["Required for the direct method."]}),
        ({"method": "ahp"}, {"comparisons": ["Required for the ahp method."]}),
        (
            {"method": "direct", "weights": {}, "comparisons": []},
            {"comparisons": ["Only for the ahp method."]},
        ),
        (
            {"method": "ahp", "weights": {}, "comparisons": []},
            {"weights": ["Only for the direct method."]},
        ),
    ],
)
def test_the_fields_must_match_the_method(coordinator, member, body, errors) -> None:
    task = started_task(coordinator, member, matrix_with_criteria(1))

    response = preview(member, task["id"], body)

    assert response.status_code == 422
    assert response.json() == invalid_input(errors)


@pytest.mark.django_db
def test_preview_by_a_non_member_gives_task_not_found(coordinator, member, stranger) -> None:
    task = started_task(coordinator, member)

    response = preview(stranger, task["id"], BAD_WEIGHTS)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_preview_of_a_missing_task_gives_task_not_found(member) -> None:
    response = preview(member, 999_999, BAD_WEIGHTS)

    assert response.status_code == 404
    assert response.json() == TASK_NOT_FOUND


@pytest.mark.django_db
def test_a_bimbee1_coordinator_who_did_not_join_gives_not_participant(
    coordinator, member, stranger
) -> None:
    task = started_task(coordinator, member, others=(stranger,), group_method="bimbee1")
    # Not active and not open as well: the role is checked first.
    close_current_iteration(task["id"])
    set_state(task["id"], "cancelled")

    response = preview(coordinator, task["id"], BAD_WEIGHTS)

    assert response.status_code == 403
    assert response.json() == NOT_PARTICIPANT


@pytest.mark.django_db
def test_a_gcbim_coordinator_previews_as_a_participant(coordinator, member) -> None:
    task = started_task(coordinator, member)
    price, battery = task["criteria"]

    response = preview(
        coordinator, task["id"], {"method": "direct", "weights": {str(price): 1, str(battery): 1}}
    )

    assert response.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["draft", "finished", "cancelled"])
def test_preview_of_a_task_that_is_not_active_gives_task_not_active(
    coordinator, member, state: str
) -> None:
    task = started_task(coordinator, member)
    close_current_iteration(task["id"])
    set_state(task["id"], state)

    response = preview(member, task["id"], BAD_WEIGHTS)

    assert response.status_code == 409
    assert response.json() == TASK_NOT_ACTIVE


@pytest.mark.django_db
def test_preview_while_the_iteration_waits_for_the_leader_gives_iteration_not_open(
    coordinator, member
) -> None:
    task = started_task(coordinator, member)
    close_current_iteration(task["id"])

    response = preview(member, task["id"], BAD_WEIGHTS)

    assert response.status_code == 409
    assert response.json() == ITERATION_NOT_OPEN


@pytest.mark.django_db
def test_preview_is_allowed_after_the_callers_own_submission(coordinator, member) -> None:
    task = started_task(coordinator, member)
    price, battery = task["criteria"]
    # A direct record keeps this test independent of the submission rules.
    Submission.objects.create(
        iteration=Iteration.objects.get(task_id=task["id"]),
        participant=Participant.objects.get(task_id=task["id"], user=member),
        entered_weights={},
        results={},
    )

    response = preview(
        member, task["id"], {"method": "direct", "weights": {str(price): 1, str(battery): 1}}
    )

    assert response.status_code == 200
    assert Submission.objects.count() == 1


@pytest.mark.django_db
def test_preview_ranks_only_the_alternatives_still_active(coordinator, member, stranger) -> None:
    task = started_task(
        coordinator, member, THESIS_MATRIX, others=(stranger,), group_method="bimbee1"
    )
    a1, a2, a3, a4 = task["alternatives"]
    # Set up directly as if BIMBee1 dropped a1 in iteration 1 (Table 2.11);
    # `test_bimbee1_flow` runs it.
    Alternative.objects.filter(pk=a1).update(eliminated_in=1)
    Iteration.objects.filter(task_id=task["id"]).update(state=IterationState.RESOLVED)
    Iteration.objects.create(task_id=task["id"], number=2)

    response = preview(member, task["id"], direct(task, THESIS_WEIGHTS[0]))

    # Normalisation is not recomputed (thesis §2.2), so E1's S2 … S4 stay as in Table 2.3.
    assert response.json()["individual_results"] == {
        str(a2): pytest.approx(0.71, abs=0.005),
        str(a3): pytest.approx(0.75, abs=0.005),
        str(a4): pytest.approx(0.83, abs=0.005),
    }
    assert response.json()["ranking"] == [[a4], [a3], [a2]]


@pytest.mark.django_db
def test_tied_alternatives_share_a_group_in_position_order(coordinator, member) -> None:
    tie = {
        "alternatives": [{"name": "Atlas"}, {"name": "Borea"}, {"name": "Cirrus"}],
        "criteria": [{"name": "Speed", "direction": "max"}],
        "scores": [[5.0], [10.0], [5.0]],
    }
    task = started_task(coordinator, member, tie)
    atlas, borea, cirrus = task["alternatives"]
    (speed,) = task["criteria"]

    response = preview(member, task["id"], {"method": "direct", "weights": {str(speed): 1}})

    assert response.json()["ranking"] == [[borea], [atlas, cirrus]]
