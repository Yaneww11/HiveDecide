import itertools
import math

import pytest

from hive_decide.core.errors import CoreInputError
from hive_decide.core.weights import (
    CR_THRESHOLD,
    MAX_AHP_CRITERIA,
    RANDOM_INDEX,
    AhpResult,
    ahp_weights,
    is_consistent,
    normalize_weights,
)


def test_direct_weights_are_divided_by_their_sum() -> None:
    weights = normalize_weights({"price": 3.0, "quality": 2.0, "support": 5.0})

    assert weights == pytest.approx({"price": 0.3, "quality": 0.2, "support": 0.5})


def test_a_zero_direct_weight_is_allowed() -> None:
    assert normalize_weights({"price": 0.0, "quality": 4.0}) == pytest.approx(
        {"price": 0.0, "quality": 1.0}
    )


def test_direct_weights_do_not_mutate_the_input() -> None:
    raw = {"price": 1.0, "quality": 1.0}

    normalize_weights(raw)

    assert raw == {"price": 1.0, "quality": 1.0}


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        pytest.param({}, "no criteria", id="empty"),
        pytest.param({"price": -1.0, "quality": 2.0}, "'price'", id="negative"),
        pytest.param({"price": math.nan, "quality": 2.0}, "'price'", id="nan"),
        pytest.param({"price": math.inf, "quality": 2.0}, "'price'", id="inf"),
        pytest.param({"price": 0.0, "quality": 0.0}, "all zero", id="all-zero"),
    ],
)
def test_invalid_direct_weights_are_rejected(raw: dict[str, float], message: str) -> None:
    with pytest.raises(CoreInputError, match=message):
        normalize_weights(raw)


CRITERIA = ("price", "quality", "support")

# Thesis §2.3: E₁ says v₁₂ = 2, v₃₁ = 2, v₃₂ = 3; only pairs with i < j are passed.
E1_COMPARISONS = {
    ("price", "quality"): 2.0,
    ("price", "support"): 1 / 2,
    ("quality", "support"): 1 / 3,
}


def test_thesis_comparisons_of_e1_give_weights_lambda_max_and_cr() -> None:
    result = ahp_weights(CRITERIA, E1_COMPARISONS)

    assert result.weights == pytest.approx(
        {"price": 0.30, "quality": 0.16, "support": 0.54}, abs=0.005
    )
    assert math.fsum(result.weights.values()) == pytest.approx(1.0)
    assert result.lambda_max == pytest.approx(3.009, abs=0.0005)
    assert result.ci == pytest.approx(0.005, abs=0.0005)
    assert result.cr == pytest.approx(0.009, abs=0.0005)


def test_a_single_criterion_gets_weight_one_without_comparisons() -> None:
    result = ahp_weights(["price"], {})

    assert result == AhpResult(weights={"price": 1.0}, lambda_max=1.0, ci=0.0, cr=0.0)


def test_two_criteria_are_always_consistent() -> None:
    result = ahp_weights(["price", "quality"], {("price", "quality"): 3.0})

    assert result.weights == pytest.approx({"price": 0.75, "quality": 0.25})
    assert (result.lambda_max, result.ci, result.cr) == (2.0, 0.0, 0.0)


def test_the_thesis_comparisons_of_e1_pass_the_consistency_check() -> None:
    assert is_consistent(ahp_weights(CRITERIA, E1_COMPARISONS))


def test_inconsistent_comparisons_give_a_high_cr_without_raising() -> None:
    # Intransitive: price > quality > support > price, each by 5.
    result = ahp_weights(
        CRITERIA,
        {("price", "quality"): 5.0, ("price", "support"): 1 / 5, ("quality", "support"): 5.0},
    )

    assert result.cr > CR_THRESHOLD
    assert not is_consistent(result)
    assert math.fsum(result.weights.values()) == pytest.approx(1.0)


def test_the_consistency_check_accepts_a_cr_equal_to_the_threshold() -> None:
    assert is_consistent(AhpResult(weights={"price": 1.0}, lambda_max=3.0, ci=0.0, cr=0.10))


def test_the_constants_match_saaty_2008() -> None:
    assert CR_THRESHOLD == 0.10
    assert MAX_AHP_CRITERIA == 10
    assert dict(RANDOM_INDEX) == {
        1: 0.0, 2: 0.0, 3: 0.52, 4: 0.89, 5: 1.11,
        6: 1.25, 7: 1.35, 8: 1.40, 9: 1.45, 10: 1.49,
    }  # fmt: skip


def equal_comparisons(criteria: list[str]) -> dict[tuple[str, str], float]:
    return dict.fromkeys(itertools.combinations(criteria, 2), 1.0)


@pytest.mark.parametrize(
    ("criteria", "message"),
    [
        pytest.param([], "no criteria", id="empty"),
        pytest.param(["price", "quality", "price"], "'price'.*more than once", id="duplicate"),
        pytest.param([f"c{index}" for index in range(11)], "at most 10", id="too-many"),
    ],
)
def test_invalid_ahp_criteria_are_rejected(criteria: list[str], message: str) -> None:
    with pytest.raises(CoreInputError, match=message):
        ahp_weights(criteria, equal_comparisons(criteria))


def test_ten_criteria_are_allowed() -> None:
    criteria = [f"c{index}" for index in range(10)]
    result = ahp_weights(criteria, equal_comparisons(criteria))

    assert result.weights == pytest.approx(dict.fromkeys(criteria, 0.1))
    assert result.cr == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize(
    ("comparisons", "message"),
    [
        pytest.param(
            {("price", "quality"): 2.0, ("price", "support"): 0.5},
            r"Missing.*\('quality', 'support'\)",
            id="missing",
        ),
        pytest.param(
            {**E1_COMPARISONS, ("price", "price"): 1.0},
            r"Unexpected.*\('price', 'price'\)",
            id="extra",
        ),
        pytest.param(
            {("quality", "price"): 0.5, ("price", "support"): 0.5, ("quality", "support"): 3.0},
            r"\('quality', 'price'\)",
            id="reversed",
        ),
        pytest.param(
            {**E1_COMPARISONS, ("price", "speed"): 2.0},
            r"\('price', 'speed'\)",
            id="unknown",
        ),
        pytest.param(
            {**E1_COMPARISONS, ("price", "quality"): 10.0},
            r"\('price', 'quality'\).*\[1/9, 9\]",
            id="above-9",
        ),
        pytest.param(
            {**E1_COMPARISONS, ("price", "quality"): 0.1},
            r"\('price', 'quality'\).*\[1/9, 9\]",
            id="below-1/9",
        ),
        pytest.param(
            {**E1_COMPARISONS, ("price", "quality"): math.nan},
            r"\('price', 'quality'\)",
            id="nan",
        ),
        pytest.param(
            {**E1_COMPARISONS, ("price", "quality"): math.inf},
            r"\('price', 'quality'\)",
            id="inf",
        ),
    ],
)
def test_invalid_ahp_comparisons_are_rejected(
    comparisons: dict[tuple[str, str], float], message: str
) -> None:
    with pytest.raises(CoreInputError, match=message):
        ahp_weights(CRITERIA, comparisons)


@pytest.mark.parametrize("value", [1 / 9, 9.0])
def test_comparisons_at_the_ends_of_the_scale_are_allowed(value: float) -> None:
    assert ahp_weights(["price", "quality"], {("price", "quality"): value}).cr == 0.0
