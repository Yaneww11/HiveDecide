"""The Ranking: an ordering of alternatives, best first, with ties (ADR-0002)."""

import math
from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from typing import Final

from hive_decide.core.errors import CoreInputError

TOLERANCE: Final = 1e-9


@dataclass(frozen=True, slots=True)
class Ranking[A: Hashable]:
    """Groups of alternatives, best group first; a group of two or more is a tie."""

    groups: tuple[frozenset[A], ...]

    def __post_init__(self) -> None:
        if not self.groups:
            raise CoreInputError("A ranking has no groups.")
        seen: set[A] = set()
        for index, group in enumerate(self.groups):
            if not group:
                raise CoreInputError(f"Group {index} of the ranking is empty.")
            repeated = seen & group
            if repeated:
                names = ", ".join(sorted(map(repr, repeated)))
                raise CoreInputError(f"Alternatives appear in more than one group: {names}.")
            seen |= group

    @property
    def alternatives(self) -> frozenset[A]:
        """Every alternative in the ranking, whatever its group."""
        return frozenset().union(*self.groups)

    def positions(self) -> dict[A, float]:
        """Mid-ranks, 1-based (ADR-0002).

        A group on places p+1 … p+g gives each member p + (g + 1)/2.
        """
        positions: dict[A, float] = {}
        places_before = 0
        for group in self.groups:
            size = len(group)
            for alternative in group:
                positions[alternative] = places_before + (size + 1) / 2
            places_before += size
        return positions


def ranking_from_results[A: Hashable](results: Mapping[A, float]) -> Ranking[A]:
    """Rank individual or group results, higher is better, ties by the anchor rule (ADR-0002).

    No thesis formula: an alternative joins the current group when its result is within
    `TOLERANCE` of that group's first (highest) result.
    """
    if not results:
        raise CoreInputError("No results given.")
    for alternative, result in results.items():
        if not math.isfinite(result):
            raise CoreInputError(f"Result of {alternative!r} is not finite: {result}.")
    ordered = sorted(results.items(), key=lambda item: item[1], reverse=True)
    groups: list[set[A]] = []
    anchor = 0.0
    for alternative, result in ordered:
        if groups and anchor - result <= TOLERANCE:
            groups[-1].add(alternative)
        else:
            groups.append({alternative})
            anchor = result
    return Ranking(tuple(frozenset(group) for group in groups))
