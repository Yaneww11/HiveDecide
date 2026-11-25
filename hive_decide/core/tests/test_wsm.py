import pytest

from hive_decide.core.errors import CoreInputError
from hive_decide.core.normalization import Direction, normalize
from hive_decide.core.ranking import Ranking, ranking_from_results
from hive_decide.core.wsm import wsm

# Thesis Table 2.1, normalised by (2.4) into Table 2.2.
NORMALIZED = normalize(
    {
        "a1": {"price": 30.0, "quality": 8.0, "support": 5.0},
        "a2": {"price": 25.0, "quality": 6.0, "support": 7.0},
        "a3": {"price": 20.0, "quality": 10.0, "support": 5.0},
        "a4": {"price": 40.0, "quality": 9.0, "support": 10.0},
    },
    {
        "price": Direction.MINIMIZE,
        "quality": Direction.MAXIMIZE,
        "support": Direction.MAXIMIZE,
    },
)


def ranking(*order: str) -> Ranking[str]:
    return Ranking(tuple(frozenset({alternative}) for alternative in order))


# Thesis Table 2.3: weights (price; quality; support), S₁…S₄ rounded there, and Pₑ.
@pytest.mark.parametrize(
    ("weights", "results", "expected_ranking"),
    [
        pytest.param(
            (0.3, 0.2, 0.5), (0.61, 0.71, 0.75, 0.83), ranking("a4", "a3", "a2", "a1"), id="E1"
        ),
        pytest.param(
            (0.7, 0.2, 0.1), (0.68, 0.75, 0.95, 0.63), ranking("a3", "a2", "a1", "a4"), id="E2"
        ),
        pytest.param(
            (0.1, 0.4, 0.5), (0.64, 0.67, 0.75, 0.91), ranking("a4", "a3", "a2", "a1"), id="E3"
        ),
    ],
)
def test_thesis_weights_give_the_individual_results_and_rankings_of_table_2_3(
    weights: tuple[float, float, float],
    results: tuple[float, float, float, float],
    expected_ranking: Ranking[str],
) -> None:
    individual = wsm(NORMALIZED, dict(zip(("price", "quality", "support"), weights, strict=True)))

    assert individual == pytest.approx(
        dict(zip(("a1", "a2", "a3", "a4"), results, strict=True)), abs=0.005
    )
    assert ranking_from_results(individual) == expected_ranking


WEIGHTS = {"price": 0.3, "quality": 0.2, "support": 0.5}


def test_an_empty_matrix_has_no_results() -> None:
    with pytest.raises(CoreInputError, match="no alternatives"):
        wsm({}, WEIGHTS)


@pytest.mark.parametrize(
    "weights",
    [
        pytest.param({"price": 0.5, "quality": 0.5}, id="missing"),
        pytest.param({**WEIGHTS, "speed": 0.0}, id="extra"),
    ],
)
def test_weights_must_name_exactly_the_criteria_of_the_matrix(weights: dict[str, float]) -> None:
    with pytest.raises(CoreInputError, match="'a1'"):
        wsm(NORMALIZED, weights)


def test_only_the_rows_passed_in_are_scored_and_their_results_do_not_change() -> None:
    # The service drops eliminated alternatives (BIMBee1); normalisation stays as it was.
    remaining = {alternative: NORMALIZED[alternative] for alternative in ("a3", "a4")}

    individual = wsm(remaining, WEIGHTS)

    assert individual == pytest.approx({"a3": 0.75, "a4": 0.83}, abs=0.005)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_weights_must_be_finite(bad: float) -> None:
    with pytest.raises(CoreInputError, match="'quality'"):
        wsm(NORMALIZED, {**WEIGHTS, "quality": bad})


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_normalised_scores_must_be_finite(bad: float) -> None:
    normalized = {**NORMALIZED, "a2": {**NORMALIZED["a2"], "support": bad}}

    with pytest.raises(CoreInputError, match=r"'a2'.*'support'"):
        wsm(normalized, WEIGHTS)
