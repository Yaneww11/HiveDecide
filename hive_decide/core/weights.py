"""Criterion weights of one participant: direct values or AHP pairwise comparisons."""

import itertools
import math
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

import numpy as np

from hive_decide.core.errors import CoreInputError

CR_THRESHOLD: Final = 0.10
"""Comparisons are consistent enough when CR <= 0.10 (Saaty 2008, p. 264)."""

MAX_AHP_CRITERIA: Final = 10

# Saaty's 1-9 scale and its reciprocals; the decisions service restricts input to the 17 values.
_MIN_COMPARISON: Final = 1 / 9
_MAX_COMPARISON: Final = 9.0

# Saaty, T. L. (2008). RACSAM 102(2), 251-318, Table 6. doi:10.1007/BF03191825
RANDOM_INDEX: Final[Mapping[int, float]] = MappingProxyType(
    {1: 0.0, 2: 0.0, 3: 0.52, 4: 0.89, 5: 1.11, 6: 1.25, 7: 1.35, 8: 1.40, 9: 1.45, 10: 1.49}
)


def normalize_weights[C: Hashable](raw: Mapping[C, float]) -> dict[C, float]:
    """Direct weights, conditions (2.5): wⱼ = rawⱼ / Σ raw, so the weights sum to 1."""
    if not raw:
        raise CoreInputError("The weights have no criteria.")
    for criterion, value in raw.items():
        if not (math.isfinite(value) and value >= 0):
            raise CoreInputError(
                f"Weight of {criterion!r} must be non-negative and finite: {value}."
            )
    total = sum(raw.values())
    # Exact: the values are non-negative, so only all zeros sum to 0; tiny weights are valid.
    if total == 0:
        raise CoreInputError("The weights are all zero.")
    return {criterion: value / total for criterion, value in raw.items()}


@dataclass(frozen=True, slots=True)
class AhpResult[C: Hashable]:
    """AHP weights of one participant with the consistency of the comparisons."""

    weights: dict[C, float]
    lambda_max: float
    ci: float
    cr: float


def ahp_weights[C: Hashable](
    criteria: Sequence[C],
    comparisons: Mapping[tuple[C, C], float],
) -> AhpResult[C]:
    """AHP: principal eigenvector weights (2.6), consistency index and ratio (2.8).

    `comparisons` holds v for each pair (cᵢ, cⱼ) with i < j in the order of `criteria`;
    the diagonal is 1 and the lower triangle holds the reciprocals.
    """
    _check_ahp_input(criteria, comparisons)
    k = len(criteria)
    matrix = np.ones((k, k))
    for (i, first), (j, second) in itertools.combinations(enumerate(criteria), 2):
        value = comparisons[(first, second)]
        matrix[i, j] = value
        matrix[j, i] = 1 / value
    eigenvalues, eigenvectors = np.linalg.eig(matrix)
    principal = int(np.argmax(eigenvalues.real))
    vector = eigenvectors[:, principal].real
    if k <= 2:
        # A 1x1 or 2x2 reciprocal matrix is always consistent, and (2.8) divides by zero.
        lambda_max, ci, cr = float(k), 0.0, 0.0
    else:
        lambda_max = float(eigenvalues[principal].real)
        ci = (lambda_max - k) / (k - 1)
        cr = ci / RANDOM_INDEX[k]
    return AhpResult(
        weights={
            criterion: float(weight)
            for criterion, weight in zip(criteria, vector / vector.sum(), strict=True)
        },
        lambda_max=lambda_max,
        ci=ci,
        cr=cr,
    )


def is_consistent[C: Hashable](result: AhpResult[C]) -> bool:
    """AHP consistency check (2.8): the comparisons are acceptable when CR <= 0.10."""
    return result.cr <= CR_THRESHOLD


def _check_ahp_input[C: Hashable](
    criteria: Sequence[C], comparisons: Mapping[tuple[C, C], float]
) -> None:
    if not criteria:
        raise CoreInputError("AHP has no criteria.")
    seen: set[C] = set()
    for criterion in criteria:
        if criterion in seen:
            raise CoreInputError(f"Criterion {criterion!r} appears more than once.")
        seen.add(criterion)
    if len(criteria) > MAX_AHP_CRITERIA:
        raise CoreInputError(
            f"AHP allows at most {MAX_AHP_CRITERIA} criteria, got {len(criteria)}."
        )
    expected = set(itertools.combinations(criteria, 2))
    unexpected = comparisons.keys() - expected
    if unexpected:
        raise CoreInputError(
            f"Unexpected comparisons {sorted(map(repr, unexpected))}; each pair must be "
            "given once, in the order of the criteria."
        )
    missing = expected - comparisons.keys()
    if missing:
        raise CoreInputError(f"Missing comparisons {sorted(map(repr, missing))}.")
    for pair, value in comparisons.items():
        if not (math.isfinite(value) and _MIN_COMPARISON <= value <= _MAX_COMPARISON):
            raise CoreInputError(f"Comparison {pair!r} must be in [1/9, 9]: {value}.")
