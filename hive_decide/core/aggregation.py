"""Ordinal aggregation of individual rankings into a group result: Borda and Copeland."""

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass

from hive_decide.core.errors import CoreInputError
from hive_decide.core.ranking import Ranking, ranking_from_results


@dataclass(frozen=True, slots=True)
class CopelandResult:
    """Copeland group result of one alternative: score C (2.18) and Borda total B (2.16)."""

    c: int
    b: float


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


def copeland[A: Hashable](rankings: Sequence[Ranking[A]]) -> dict[A, CopelandResult]:
    """Copeland's method, formula (2.18): C(aᵢ) = duels won - duels lost.

    A duel is won when N(aᵢ, aⱼ) > N(aⱼ, aᵢ) (2.14); a tied duel changes nothing.
    Each result also carries the Borda total B (2.16) of the same rankings.
    """
    counts = pairwise_counts(rankings)
    totals = borda(rankings)
    scores = dict.fromkeys(totals, 0)
    for (first, second), count in counts.items():
        if count > counts[second, first]:
            scores[first] += 1
            scores[second] -= 1
    return {
        alternative: CopelandResult(c=scores[alternative], b=totals[alternative])
        for alternative in totals
    }


def copeland_ranking[A: Hashable](results: Mapping[A, CopelandResult]) -> Ranking[A]:
    """Copeland group ranking (2.18): higher C is better; equal C is ordered by B.

    C is an integer and compared exactly. Within equal C, B uses the anchor rule
    (ADR-0002), so a tie in both C and B stays a tie.
    """
    if not results:
        raise CoreInputError("No results given.")
    by_score: dict[int, dict[A, float]] = {}
    for alternative, result in results.items():
        by_score.setdefault(result.c, {})[alternative] = result.b
    groups: list[frozenset[A]] = []
    for score in sorted(by_score, reverse=True):
        groups.extend(ranking_from_results(by_score[score]).groups)
    return Ranking(tuple(groups))


def pairwise_counts[A: Hashable](rankings: Sequence[Ranking[A]]) -> dict[tuple[A, A], int]:
    """Pairwise duels, formula (2.14): N(aᵢ, aⱼ) = |{e : rₑ(aᵢ) < rₑ(aⱼ)}|, i ≠ j.

    A pair tied in a ranking counts for neither side.
    """
    alternatives = _common_alternatives(rankings)
    counts = {
        (first, second): 0 for first in alternatives for second in alternatives if first != second
    }
    for ranking in rankings:
        positions = ranking.positions()
        for first, second in counts:
            if positions[first] < positions[second]:
                counts[first, second] += 1
    return counts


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
