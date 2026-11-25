"""Linear normalisation of the decision matrix against the best value of each criterion."""

import math
from collections.abc import Hashable, Mapping
from enum import StrEnum

from hive_decide.core.errors import CoreInputError


class Direction(StrEnum):
    """Whether a criterion is better when its score is higher or lower."""

    MAXIMIZE = "maximize"
    MINIMIZE = "minimize"


def normalize[A: Hashable, C: Hashable](
    matrix: Mapping[A, Mapping[C, float]],
    directions: Mapping[C, Direction],
) -> dict[A, dict[C, float]]:
    """Linear normalisation, formula (2.4).

    r = x / column max for a maximised criterion and r = column min / x for a minimised
    one, so the best alternative on each criterion gets 1.
    """
    if not matrix:
        raise CoreInputError("The matrix has no alternatives.")
    if not directions:
        raise CoreInputError("The matrix has no criteria.")
    for alternative, row in matrix.items():
        if row.keys() != directions.keys():
            raise CoreInputError(
                f"Row {alternative!r} has criteria {sorted(map(repr, row))}, "
                f"expected {sorted(map(repr, directions))}."
            )
        for criterion, score in row.items():
            # (2.4) divides by the score and by the column best, so both must be positive.
            if not (math.isfinite(score) and score > 0):
                raise CoreInputError(
                    f"Score of {alternative!r} on {criterion!r} must be positive and finite: "
                    f"{score}."
                )
    best: dict[C, float] = {}
    for criterion, direction in directions.items():
        column = [row[criterion] for row in matrix.values()]
        best[criterion] = max(column) if direction is Direction.MAXIMIZE else min(column)
    return {
        alternative: {
            criterion: (
                score / best[criterion]
                if directions[criterion] is Direction.MAXIMIZE
                else best[criterion] / score
            )
            for criterion, score in row.items()
        }
        for alternative, row in matrix.items()
    }
