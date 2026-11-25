"""One BIMBee1 elimination step (2.25): the alternatives eliminated after an iteration."""

import math
from collections.abc import Hashable, Mapping
from dataclasses import dataclass

from hive_decide.core.aggregation import CopelandResult
from hive_decide.core.errors import CoreInputError
from hive_decide.core.ranking import TOLERANCE

type GroupResult = float | CopelandResult


@dataclass(frozen=True, slots=True)
class Elimination[A: Hashable]:
    """The alternatives eliminated after an iteration and the boundary b_q that chose them."""

    eliminated: frozenset[A]
    boundary: GroupResult


def eliminate[A: Hashable](
    group_results: Mapping[A, float] | Mapping[A, CopelandResult],
    t: int,
    q: int,
) -> Elimination[A]:
    """BIMBee1 elimination, formula (2.25).

    `group_results` covers exactly the alternatives still in the task. The boundary b_q is
    the q'-th lowest group result, q' = min(q, remaining - t). Every alternative at or below
    b_q is eliminated, even more than q', because capping the number would need an arbitrary
    tie-break. If that would leave fewer than t, only those strictly below b_q go.

    Borda totals compare with `TOLERANCE`; Copeland results compare by C exactly, then by B
    with `TOLERANCE`. A result is at the boundary when it is within `TOLERANCE` of b_q itself,
    not of a group anchor as in `ranking_from_results`; the two differ only for results
    spread over more than `TOLERANCE`.
    """
    remaining = len(group_results)
    if t < 1:
        raise CoreInputError(f"t must be at least 1, got {t}.")
    if q < 1:
        raise CoreInputError(f"q must be at least 1, got {q}.")
    if remaining <= t:
        raise CoreInputError(f"{remaining} alternatives remain, which is not more than t = {t}.")
    _check_results(group_results)

    q_prime = min(q, remaining - t)
    boundary = sorted(group_results.values(), key=_as_pair)[q_prime - 1]
    at_or_below = frozenset(
        alternative
        for alternative, result in group_results.items()
        if _compare(result, boundary) <= 0
    )
    if remaining - len(at_or_below) >= t:
        return Elimination(at_or_below, boundary)
    below = frozenset(
        alternative
        for alternative in at_or_below
        if _compare(group_results[alternative], boundary) < 0
    )
    return Elimination(below, boundary)


def _check_results[A: Hashable](group_results: Mapping[A, GroupResult]) -> None:
    copeland_flags = {isinstance(result, CopelandResult) for result in group_results.values()}
    if len(copeland_flags) > 1:
        raise CoreInputError("Group results mix Borda totals and Copeland results.")
    for alternative, result in group_results.items():
        if not math.isfinite(_as_pair(result)[1]):
            raise CoreInputError(f"Group result of {alternative!r} is not finite: {result}.")


def _as_pair(result: GroupResult) -> tuple[int, float]:
    """(C, B) under Copeland; a Borda total B becomes (0, B), as the kinds never mix."""
    if isinstance(result, CopelandResult):
        return result.c, result.b
    return 0, result


def _compare(result: GroupResult, boundary: GroupResult) -> int:
    """-1, 0 or 1 as `result` is below, at or above `boundary`: C exactly, then B with tolerance."""
    result_c, result_b = _as_pair(result)
    boundary_c, boundary_b = _as_pair(boundary)
    if result_c != boundary_c:
        return -1 if result_c < boundary_c else 1
    if abs(result_b - boundary_b) <= TOLERANCE:
        return 0
    return -1 if result_b < boundary_b else 1
