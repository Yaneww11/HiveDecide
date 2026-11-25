"""Ordinal aggregation of individual rankings into a group result: Borda."""

from collections.abc import Hashable, Mapping, Sequence

from hive_decide.core.errors import CoreInputError
from hive_decide.core.ranking import Ranking, ranking_from_results


def borda[A: Hashable](rankings: Sequence[Ranking[A]]) -> dict[A, float]:
    """Borda count, formula (2.16): B(a) = Σₑ (n - rₑ(a)).

    rₑ(a) is the mid-rank of a in ranking e (ADR-0002), so a tie gives fractional points.
    """
    alternatives = _common_alternatives(rankings)
    n = len(alternatives)
    totals: dict[A, float] = dict.fromkeys(alternatives, 0.0)
    for ranking in rankings:
        for alternative, position in ranking.positions().items():
            totals[alternative] += n - position
    return totals


def borda_ranking[A: Hashable](totals: Mapping[A, float]) -> Ranking[A]:
    """Borda group ranking (2.16): higher total is better, ties by the anchor rule (ADR-0002)."""
    return ranking_from_results(totals)


def _common_alternatives[A: Hashable](rankings: Sequence[Ranking[A]]) -> frozenset[A]:
    if not rankings:
        raise CoreInputError("No rankings given.")
    alternatives = rankings[0].alternatives
    for index, ranking in enumerate(rankings[1:], start=1):
        if ranking.alternatives != alternatives:
            raise CoreInputError(
                f"Ranking {index} covers {sorted(map(repr, ranking.alternatives))}, "
                f"but ranking 0 covers {sorted(map(repr, alternatives))}."
            )
    return alternatives
