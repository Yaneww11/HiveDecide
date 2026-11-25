import pytest

from hive_decide.core.aggregation import borda, borda_ranking
from hive_decide.core.errors import CoreInputError
from hive_decide.core.ranking import Ranking


def ranking(*order: str) -> Ranking[str]:
    return Ranking(tuple(frozenset({alternative}) for alternative in order))


# Thesis Table 2.3: P₁ = P₃ = (a₄, a₃, a₂, a₁), P₂ = (a₃, a₂, a₁, a₄).
THESIS_RANKINGS = [
    ranking("a4", "a3", "a2", "a1"),
    ranking("a3", "a2", "a1", "a4"),
    ranking("a4", "a3", "a2", "a1"),
]


def test_thesis_rankings_give_the_borda_totals_of_table_2_6() -> None:
    totals = borda(THESIS_RANKINGS)

    assert totals == pytest.approx({"a1": 1.0, "a2": 4.0, "a3": 7.0, "a4": 6.0})


def test_a_tie_in_an_individual_ranking_gives_fractional_totals() -> None:
    # E₁: a ≻ b ~ c ≻ d, mid-ranks (1, 2.5, 2.5, 4), points n - r = (3, 1.5, 1.5, 0).
    # E₂: d ≻ c ≻ b ≻ a, points (0, 1, 2, 3).
    tied = Ranking((frozenset({"a"}), frozenset({"b", "c"}), frozenset({"d"})))

    totals = borda([tied, ranking("d", "c", "b", "a")])

    assert totals == pytest.approx({"a": 3.0, "b": 2.5, "c": 3.5, "d": 3.0})


def test_thesis_totals_give_the_borda_group_ranking_of_table_2_7() -> None:
    group = borda_ranking(borda(THESIS_RANKINGS))

    assert group == ranking("a3", "a4", "a2", "a1")


def test_totals_within_tolerance_of_the_group_anchor_tie_in_the_group_ranking() -> None:
    group = borda_ranking({"a": 4.0000000012, "b": 4.0000000006, "c": 4.0})

    assert group.groups == (frozenset({"a", "b"}), frozenset({"c"}))


def test_borda_needs_at_least_one_ranking() -> None:
    with pytest.raises(CoreInputError, match="No rankings"):
        borda([])


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(ranking("a", "b"), id="missing"),
        pytest.param(ranking("a", "b", "c", "d"), id="extra"),
        pytest.param(ranking("a", "b", "d"), id="different"),
    ],
)
def test_borda_rankings_must_cover_the_same_alternatives(other: Ranking[str]) -> None:
    with pytest.raises(CoreInputError, match="Ranking 1"):
        borda([ranking("a", "b", "c"), other])
