from collections.abc import Callable

import pytest

from hive_decide.core.aggregation import (
    CopelandResult,
    borda,
    borda_ranking,
    copeland,
    copeland_ranking,
    pairwise_counts,
)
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


def test_thesis_rankings_give_the_pairwise_counts_of_table_2_5() -> None:
    counts = pairwise_counts(THESIS_RANKINGS)

    # Row a₁ … a₄ against column a₁ … a₄; the diagonal is not a duel.
    table_2_5 = {
        "a1": {"a2": 0, "a3": 0, "a4": 1},
        "a2": {"a1": 3, "a3": 0, "a4": 1},
        "a3": {"a1": 3, "a2": 3, "a4": 1},
        "a4": {"a1": 2, "a2": 2, "a3": 2},
    }
    expected = {
        (row, column): count
        for row, counts in table_2_5.items()
        for column, count in counts.items()
    }
    assert counts == expected


def test_thesis_rankings_give_copeland_scores_with_borda_totals() -> None:
    results = copeland(THESIS_RANKINGS)

    # Section 2.7.3: C = (-3, -1, 1, 3); B from Table 2.6.
    assert results == {
        "a1": CopelandResult(c=-3, b=1.0),
        "a2": CopelandResult(c=-1, b=4.0),
        "a3": CopelandResult(c=1, b=7.0),
        "a4": CopelandResult(c=3, b=6.0),
    }


def test_thesis_results_give_the_copeland_group_ranking_of_table_2_7() -> None:
    group = copeland_ranking(copeland(THESIS_RANKINGS))

    assert group == ranking("a4", "a3", "a2", "a1")


def test_a_pair_tied_in_a_ranking_counts_for_neither_side() -> None:
    tied = Ranking((frozenset({"a", "b"}), frozenset({"c"})))

    counts = pairwise_counts([tied, ranking("b", "a", "c")])

    assert counts[("a", "b")] == 0
    assert counts[("b", "a")] == 1


def test_a_tied_duel_changes_no_copeland_score() -> None:
    # N(a, b) = N(b, a) = 1; both beat c twice.
    results = copeland([ranking("a", "b", "c"), ranking("b", "a", "c")])

    assert {alternative: result.c for alternative, result in results.items()} == {
        "a": 1,
        "b": 1,
        "c": -2,
    }


def test_equal_copeland_scores_are_ordered_by_borda_totals() -> None:
    group = copeland_ranking(
        {
            "a": CopelandResult(c=0, b=3.0),
            "b": CopelandResult(c=0, b=5.0),
            "c": CopelandResult(c=1, b=1.0),
        }
    )

    assert group == ranking("c", "b", "a")


def test_equal_copeland_scores_and_borda_totals_stay_tied() -> None:
    # a and b: C = 1, B = 3 each (hand calculation); c: C = -2, B = 0.
    group = copeland_ranking(copeland([ranking("a", "b", "c"), ranking("b", "a", "c")]))

    assert group.groups == (frozenset({"a", "b"}), frozenset({"c"}))


def test_borda_totals_within_tolerance_tie_under_equal_copeland_scores() -> None:
    group = copeland_ranking(
        {"a": CopelandResult(c=0, b=3.0000000005), "b": CopelandResult(c=0, b=3.0)}
    )

    assert group.groups == (frozenset({"a", "b"}),)


@pytest.mark.parametrize("method", [copeland, pairwise_counts])
def test_copeland_needs_at_least_one_ranking(
    method: Callable[[list[Ranking[str]]], object],
) -> None:
    with pytest.raises(CoreInputError, match="No rankings"):
        method([])


@pytest.mark.parametrize("method", [copeland, pairwise_counts])
def test_copeland_rankings_must_cover_the_same_alternatives(
    method: Callable[[list[Ranking[str]]], object],
) -> None:
    with pytest.raises(CoreInputError, match="Ranking 1"):
        method([ranking("a", "b", "c"), ranking("a", "b", "d")])
