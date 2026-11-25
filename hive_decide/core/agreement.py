"""Agreement between a decision maker's ranking and the group ranking (2.21)-(2.23), ADR-0002."""

import math
from collections.abc import Hashable, Sequence
from dataclasses import dataclass

from hive_decide.core.errors import CoreInputError
from hive_decide.core.ranking import Ranking


@dataclass(frozen=True, slots=True)
class Agreement:
    """Agreement of one decision maker's ranking with the group ranking."""

    rho: float
    tau: float
    distance: float


@dataclass(frozen=True, slots=True)
class AverageAgreement:
    """Mean rho and tau over the decision makers of an iteration."""

    rho: float
    tau: float


def agreement[A: Hashable](ranking: Ranking[A], group: Ranking[A]) -> Agreement:
    """Spearman's rho (2.21), Kendall's tau (2.23) and the distance d' (2.22) together, ADR-0002."""
    distance = kendall_distance(ranking, group)
    n = len(ranking.alternatives)
    return Agreement(
        rho=spearman(ranking, group),
        tau=_tau_from_distance(distance, n),
        distance=distance,
    )


def average_agreement(agreements: Sequence[Agreement]) -> AverageAgreement:
    """Average agreement: arithmetic means of rho (2.21) and tau (2.23) over the decision makers."""
    if not agreements:
        raise CoreInputError("No agreements given.")
    count = len(agreements)
    return AverageAgreement(
        rho=sum(item.rho for item in agreements) / count,
        tau=sum(item.tau for item in agreements) / count,
    )


def spearman[A: Hashable](ranking: Ranking[A], group: Ranking[A]) -> float:
    """Spearman's rho, formula (2.21): the Pearson correlation of the two mid-rank vectors.

    Equals (2.21) without ties. When either ranking is fully tied the correlation
    is 0/0 and rho = 0 (ADR-0002).
    """
    _check_comparable(ranking, group)
    if len(ranking.groups) == 1 or len(group.groups) == 1:
        return 0.0
    positions = ranking.positions()
    group_positions = group.positions()
    alternatives = list(positions)
    mean = (len(alternatives) + 1) / 2
    deviations = [positions[a] - mean for a in alternatives]
    group_deviations = [group_positions[a] - mean for a in alternatives]
    covariance = sum(x * y for x, y in zip(deviations, group_deviations, strict=True))
    spread = math.sqrt(sum(x * x for x in deviations) * sum(y * y for y in group_deviations))
    return covariance / spread


def kendall_distance[A: Hashable](ranking: Ranking[A], group: Ranking[A]) -> float:
    """Kendall distance, formula (2.22), with ties as the Kemeny-Snell d' = D + ½·T₁.

    D counts pairs in opposite order; T₁ counts pairs tied in exactly one of the two
    rankings (ADR-0002). Equals (2.22) without ties.
    """
    _check_comparable(ranking, group)
    places = _group_indices(ranking)
    group_places = _group_indices(group)
    alternatives = list(places)
    distance = 0.0
    for index, first in enumerate(alternatives):
        for second in alternatives[index + 1 :]:
            order = _sign(places[first] - places[second])
            group_order = _sign(group_places[first] - group_places[second])
            if order * group_order < 0:
                distance += 1.0
            elif (order == 0) != (group_order == 0):
                distance += 0.5
    return distance


def kendall_tau[A: Hashable](ranking: Ranking[A], group: Ranking[A]) -> float:
    """Kendall's τ, formula (2.23): τ = 1 - 4d'/(n(n - 1)).

    With d' the Kemeny-Snell distance this is Emond & Mason's τₓ (ADR-0002);
    without ties it equals (2.23).
    """
    return _tau_from_distance(kendall_distance(ranking, group), len(ranking.alternatives))


def _check_comparable[A: Hashable](ranking: Ranking[A], group: Ranking[A]) -> None:
    if ranking.alternatives != group.alternatives:
        raise CoreInputError(
            "The rankings must cover the same alternatives: "
            f"{sorted(map(repr, ranking.alternatives))} "
            f"and {sorted(map(repr, group.alternatives))}."
        )
    if len(ranking.alternatives) < 2:
        raise CoreInputError(
            f"Agreement needs at least 2 alternatives, got {len(ranking.alternatives)}."
        )


def _group_indices[A: Hashable](ranking: Ranking[A]) -> dict[A, int]:
    """Index of each alternative's group: equal indices mean a tie, compared exactly."""
    return {
        alternative: index for index, group in enumerate(ranking.groups) for alternative in group
    }


def _sign(difference: int) -> int:
    return (difference > 0) - (difference < 0)


def _tau_from_distance(distance: float, n: int) -> float:
    return 1 - 4 * distance / (n * (n - 1))
