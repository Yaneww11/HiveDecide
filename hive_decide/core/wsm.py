"""The Weighted Sum Model: one participant's individual results from the normalised matrix."""

import math
from collections.abc import Hashable, Mapping

from hive_decide.core.errors import CoreInputError


def wsm[A: Hashable, C: Hashable](
    normalized: Mapping[A, Mapping[C, float]],
    weights: Mapping[C, float],
) -> dict[A, float]:
    """Weighted Sum Model, formula (2.9): Sᵢ = Σⱼ wⱼ · rᵢⱼ for every row passed in.

    The caller passes only the rows to score; WSM has no notion of active or eliminated
    alternatives.
    """
    if not normalized:
        raise CoreInputError("The matrix has no alternatives.")
    for criterion, weight in weights.items():
        if not math.isfinite(weight):
            raise CoreInputError(f"Weight of {criterion!r} is not finite: {weight}.")
    for alternative, row in normalized.items():
        if row.keys() != weights.keys():
            raise CoreInputError(
                f"Row {alternative!r} has criteria {sorted(map(repr, row))}, "
                f"but the weights are for {sorted(map(repr, weights))}."
            )
        for criterion, score in row.items():
            if not math.isfinite(score):
                raise CoreInputError(
                    f"Score of {alternative!r} on {criterion!r} is not finite: {score}."
                )
    return {
        alternative: sum(weights[criterion] * score for criterion, score in row.items())
        for alternative, row in normalized.items()
    }
