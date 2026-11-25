import pytest

from hive_decide.core.errors import CoreInputError
from hive_decide.core.normalization import Direction, normalize

# Thesis Table 2.1: price (min), quality (max), support (max).
DIRECTIONS = {
    "price": Direction.MINIMIZE,
    "quality": Direction.MAXIMIZE,
    "support": Direction.MAXIMIZE,
}
MATRIX = {
    "a1": {"price": 30.0, "quality": 8.0, "support": 5.0},
    "a2": {"price": 25.0, "quality": 6.0, "support": 7.0},
    "a3": {"price": 20.0, "quality": 10.0, "support": 5.0},
    "a4": {"price": 40.0, "quality": 9.0, "support": 10.0},
}


def test_thesis_matrix_normalises_to_table_2_2() -> None:
    normalized = normalize(MATRIX, DIRECTIONS)

    # Thesis Table 2.2, rounded to two decimals there.
    expected = {
        "a1": {"price": 0.67, "quality": 0.80, "support": 0.50},
        "a2": {"price": 0.80, "quality": 0.60, "support": 0.70},
        "a3": {"price": 1.00, "quality": 1.00, "support": 0.50},
        "a4": {"price": 0.50, "quality": 0.90, "support": 1.00},
    }
    assert normalized.keys() == expected.keys()
    for alternative, row in expected.items():
        assert normalized[alternative] == pytest.approx(row, abs=0.005)


def test_an_empty_matrix_cannot_be_normalised() -> None:
    with pytest.raises(CoreInputError, match="no alternatives"):
        normalize({}, DIRECTIONS)


def test_a_matrix_needs_at_least_one_criterion() -> None:
    with pytest.raises(CoreInputError, match="no criteria"):
        normalize({"a1": {}, "a2": {}}, {})


@pytest.mark.parametrize(
    "row",
    [
        pytest.param({"price": 30.0, "quality": 8.0}, id="missing"),
        pytest.param({"price": 30.0, "quality": 8.0, "support": 5.0, "speed": 3.0}, id="extra"),
    ],
)
def test_every_row_must_have_exactly_the_criteria_of_the_directions(row: dict[str, float]) -> None:
    with pytest.raises(CoreInputError, match="'a1'"):
        normalize({**MATRIX, "a1": row}, DIRECTIONS)


@pytest.mark.parametrize("bad", [0.0, -5.0, float("nan"), float("inf"), float("-inf")])
def test_scores_must_be_positive_and_finite(bad: float) -> None:
    matrix = {**MATRIX, "a2": {**MATRIX["a2"], "quality": bad}}

    with pytest.raises(CoreInputError, match=r"'a2'.*'quality'"):
        normalize(matrix, DIRECTIONS)
