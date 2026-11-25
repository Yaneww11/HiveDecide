from collections.abc import Callable

import pytest
from scipy import stats

from hive_decide.core.agreement import (
    agreement,
    average_agreement,
    kendall_distance,
    kendall_tau,
    spearman,
)
from hive_decide.core.errors import CoreInputError
from hive_decide.core.ranking import Ranking


def ranking(*order: str) -> Ranking[str]:
    return Ranking(tuple(frozenset({alternative}) for alternative in order))


def tied(*groups: str) -> Ranking[str]:
    """`tied("a", "bc", "d")` is a ≻ b ~ c ≻ d."""
    return Ranking(tuple(frozenset(group) for group in groups))


def mid_rank_vectors(
    individual: Ranking[str], group: Ranking[str]
) -> tuple[list[float], list[float]]:
    """Both rankings' mid-ranks in one fixed order of alternatives, as scipy expects."""
    alternatives = sorted(individual.alternatives)
    positions, group_positions = individual.positions(), group.positions()
    return [positions[a] for a in alternatives], [group_positions[a] for a in alternatives]


# Thesis Table 2.3: P₁ = P₃ = (a₄, a₃, a₂, a₁), P₂ = (a₃, a₂, a₁, a₄).
E1 = ranking("a4", "a3", "a2", "a1")
E2 = ranking("a3", "a2", "a1", "a4")
E3 = E1
# Thesis Table 2.7: group rankings by Borda and by Copeland.
BORDA_GROUP = ranking("a3", "a4", "a2", "a1")
COPELAND_GROUP = ranking("a4", "a3", "a2", "a1")


@pytest.mark.parametrize(
    ("individual", "group", "expected"),
    [
        pytest.param(E1, BORDA_GROUP, 0.8, id="E1-borda"),
        pytest.param(E2, BORDA_GROUP, 0.4, id="E2-borda"),
        pytest.param(E1, COPELAND_GROUP, 1.0, id="E1-copeland"),
        pytest.param(E2, COPELAND_GROUP, -0.2, id="E2-copeland"),
    ],
)
def test_spearman_gives_the_rho_of_table_2_9(
    individual: Ranking[str], group: Ranking[str], expected: float
) -> None:
    assert spearman(individual, group) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("individual", "group"),
    [
        pytest.param(
            ranking("a", "b", "c", "d", "e"), ranking("c", "a", "e", "b", "d"), id="no-ties"
        ),
        pytest.param(
            ranking("a", "b", "c", "d", "e"), ranking("e", "d", "c", "b", "a"), id="reversed"
        ),
        pytest.param(tied("a", "bc", "d", "e"), ranking("b", "a", "e", "c", "d"), id="tie-in-one"),
        pytest.param(tied("ab", "cde"), tied("c", "ad", "be"), id="ties-in-both"),
    ],
)
def test_spearman_matches_scipy(individual: Ranking[str], group: Ranking[str]) -> None:
    assert spearman(individual, group) == pytest.approx(
        stats.spearmanr(*mid_rank_vectors(individual, group)).statistic
    )


@pytest.mark.parametrize(
    ("individual", "group"),
    [
        pytest.param(ranking("a", "b", "c"), tied("abc"), id="group-fully-tied"),
        pytest.param(tied("abc"), ranking("a", "b", "c"), id="individual-fully-tied"),
        pytest.param(tied("abc"), tied("abc"), id="both-fully-tied"),
    ],
)
def test_spearman_is_zero_when_a_ranking_is_fully_tied(
    individual: Ranking[str], group: Ranking[str]
) -> None:
    assert spearman(individual, group) == 0.0


@pytest.mark.parametrize(
    ("individual", "group", "expected"),
    [
        pytest.param(E1, BORDA_GROUP, 1.0, id="E1-borda"),
        pytest.param(E2, BORDA_GROUP, 2.0, id="E2-borda"),
        pytest.param(E1, COPELAND_GROUP, 0.0, id="E1-copeland"),
        pytest.param(E2, COPELAND_GROUP, 3.0, id="E2-copeland"),
    ],
)
def test_kendall_distance_gives_the_d_of_table_2_9(
    individual: Ranking[str], group: Ranking[str], expected: float
) -> None:
    assert kendall_distance(individual, group) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("individual", "group", "expected"),
    [
        # (b, c) is tied only in the group: d' = ½.
        pytest.param(ranking("a", "b", "c"), tied("a", "bc"), 0.5, id="tie-in-group"),
        # All three pairs are tied only in the group: d' = 3 · ½.
        pytest.param(ranking("a", "b", "c"), tied("abc"), 1.5, id="group-fully-tied"),
        # The same tie in both rankings is agreement: d' = 0.
        pytest.param(tied("ab", "c"), tied("ab", "c"), 0.0, id="same-tie"),
        # (a, b), (b, c), (c, d) are tied in exactly one ranking; the rest agree: d' = 3 · ½.
        pytest.param(tied("ab", "cd"), tied("a", "bc", "d"), 1.5, id="different-ties"),
        # (a, b) and (a, c) are reversed, (b, c) is tied only in the first: d' = 2 + ½.
        pytest.param(tied("a", "bc"), ranking("c", "b", "a"), 2.5, id="reversed-and-tied"),
    ],
)
def test_kendall_distance_counts_a_pair_tied_in_one_ranking_as_half(
    individual: Ranking[str], group: Ranking[str], expected: float
) -> None:
    assert kendall_distance(individual, group) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("individual", "group", "expected"),
    [
        pytest.param(E1, BORDA_GROUP, 2 / 3, id="E1-borda"),
        pytest.param(E2, BORDA_GROUP, 1 / 3, id="E2-borda"),
        pytest.param(E1, COPELAND_GROUP, 1.0, id="E1-copeland"),
        pytest.param(E2, COPELAND_GROUP, 0.0, id="E2-copeland"),
    ],
)
def test_kendall_tau_gives_the_tau_of_table_2_9(
    individual: Ranking[str], group: Ranking[str], expected: float
) -> None:
    assert kendall_tau(individual, group) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("individual", "group"),
    [
        pytest.param(
            ranking("a", "b", "c", "d", "e"), ranking("c", "a", "e", "b", "d"), id="mixed"
        ),
        pytest.param(
            ranking("a", "b", "c", "d", "e"), ranking("e", "d", "c", "b", "a"), id="reversed"
        ),
        pytest.param(ranking("a", "b"), ranking("a", "b"), id="two-identical"),
    ],
)
def test_kendall_tau_matches_scipy_without_ties(
    individual: Ranking[str], group: Ranking[str]
) -> None:
    expected = stats.kendalltau(*mid_rank_vectors(individual, group)).statistic

    assert kendall_tau(individual, group) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("individual", "group", "expected"),
    [
        # d' = ½, n = 3: τ = 1 - 4 · ½ / 6.
        pytest.param(ranking("a", "b", "c"), tied("a", "bc"), 2 / 3, id="tie-in-group"),
        # d' = 3/2, n = 3: τ = 1 - 4 · 3/2 / 6. Defined although rho is 0/0.
        pytest.param(ranking("a", "b", "c"), tied("abc"), 0.0, id="group-fully-tied"),
        pytest.param(tied("ab", "c"), tied("ab", "c"), 1.0, id="same-tie"),
        # d' = 3/2, n = 4: τ = 1 - 4 · 3/2 / 12.
        pytest.param(tied("ab", "cd"), tied("a", "bc", "d"), 0.5, id="different-ties"),
        # d' = 5/2, n = 3: τ = 1 - 4 · 5/2 / 6.
        pytest.param(tied("a", "bc"), ranking("c", "b", "a"), -2 / 3, id="reversed-and-tied"),
    ],
)
def test_kendall_tau_with_ties_is_tau_x(
    individual: Ranking[str], group: Ranking[str], expected: float
) -> None:
    assert kendall_tau(individual, group) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("individual", "group"),
    [
        pytest.param(ranking("a", "b"), tied("ab"), id="strict-against-tie"),
        pytest.param(tied("ab", "c"), tied("a", "bc"), id="different-ties"),
        pytest.param(tied("abc"), tied("a", "bc"), id="fully-tied-against-partial"),
    ],
)
def test_kendall_tau_is_below_one_for_different_rankings(
    individual: Ranking[str], group: Ranking[str]
) -> None:
    assert kendall_tau(individual, group) < 1.0


def test_agreement_returns_rho_tau_and_distance_of_table_2_9() -> None:
    result = agreement(E2, BORDA_GROUP)

    assert result.rho == pytest.approx(0.4)
    assert result.tau == pytest.approx(1 / 3)
    assert result.distance == pytest.approx(2.0)


@pytest.mark.parametrize(
    ("group", "rho", "tau"),
    [
        # Table 2.9, row "Средно": (0.8 + 0.4 + 0.8)/3 and (2/3 + 1/3 + 2/3)/3.
        pytest.param(BORDA_GROUP, 2 / 3, 5 / 9, id="borda"),
        # (1 - 0.2 + 1)/3 and (1 + 0 + 1)/3.
        pytest.param(COPELAND_GROUP, 0.6, 2 / 3, id="copeland"),
    ],
)
def test_average_agreement_gives_the_averages_of_table_2_9(
    group: Ranking[str], rho: float, tau: float
) -> None:
    result = average_agreement([agreement(individual, group) for individual in (E1, E2, E3)])

    assert result.rho == pytest.approx(rho)
    assert result.tau == pytest.approx(tau)


PAIR_MEASURES = [
    pytest.param(spearman, id="spearman"),
    pytest.param(kendall_distance, id="kendall_distance"),
    pytest.param(kendall_tau, id="kendall_tau"),
    pytest.param(agreement, id="agreement"),
]


@pytest.mark.parametrize("measure", PAIR_MEASURES)
@pytest.mark.parametrize(
    "group",
    [
        pytest.param(ranking("a", "b"), id="missing"),
        pytest.param(ranking("a", "b", "c", "d"), id="extra"),
        pytest.param(ranking("a", "b", "d"), id="different"),
    ],
)
def test_rankings_must_cover_the_same_alternatives(
    measure: Callable[[Ranking[str], Ranking[str]], object], group: Ranking[str]
) -> None:
    with pytest.raises(CoreInputError, match="same alternatives"):
        measure(ranking("a", "b", "c"), group)


@pytest.mark.parametrize("measure", PAIR_MEASURES)
def test_rankings_need_at_least_two_alternatives(
    measure: Callable[[Ranking[str], Ranking[str]], object],
) -> None:
    with pytest.raises(CoreInputError, match="at least 2"):
        measure(ranking("a"), ranking("a"))


def test_average_agreement_needs_at_least_one_agreement() -> None:
    with pytest.raises(CoreInputError, match="No agreements"):
        average_agreement([])
