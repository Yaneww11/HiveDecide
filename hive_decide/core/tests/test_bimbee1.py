import math

import pytest

from hive_decide.core.aggregation import CopelandResult, borda
from hive_decide.core.bimbee1 import GroupResult, eliminate
from hive_decide.core.errors import CoreInputError
from hive_decide.core.normalization import Direction, normalize
from hive_decide.core.ranking import ranking_from_results
from hive_decide.core.wsm import wsm


def test_andonov_iteration_1_eliminates_every_alternative_tied_at_the_boundary() -> None:
    # Andonov (2012): n = 20, t = 5, q = 5; the fifth lowest total is 44, shared by three.
    lowest = {"a1": 25.0, "a2": 33.0, "a3": 39.0, "a4": 40.0}
    lowest |= {"a5": 44.0, "a6": 44.0, "a7": 44.0, "a8": 46.0}
    higher = {f"b{index}": 50.0 + index for index in range(12)}

    elimination = eliminate(lowest | higher, t=5, q=5)

    assert elimination.boundary == pytest.approx(44.0)
    assert elimination.eliminated == {"a1", "a2", "a3", "a4", "a5", "a6", "a7"}


def test_andonov_iteration_3_takes_the_boundary_so_that_t_alternatives_remain() -> None:
    # 8 left, t = 5, q = 5: q' = min(5, 8 - 5) = 3.
    totals = {"a": 10.0, "b": 12.0, "c": 15.0, "d": 21.0, "e": 22.0, "f": 30.0}
    totals |= {"g": 31.0, "h": 40.0}

    elimination = eliminate(totals, t=5, q=5)

    assert elimination.boundary == pytest.approx(15.0)
    assert elimination.eliminated == {"a", "b", "c"}


def test_a_tie_at_the_boundary_that_would_leave_fewer_than_t_eliminates_nothing() -> None:
    elimination = eliminate({"x": 5.0, "y": 2.0, "z": 2.0}, t=2, q=1)

    assert elimination.boundary == pytest.approx(2.0)
    assert elimination.eliminated == frozenset()


def test_a_tie_at_the_boundary_eliminates_more_than_q_when_t_still_remain() -> None:
    elimination = eliminate({"x": 5.0, "y": 2.0, "z": 2.0}, t=1, q=1)

    assert elimination.eliminated == {"y", "z"}


def test_a_tie_at_the_boundary_that_would_leave_fewer_than_t_eliminates_only_those_below() -> None:
    # q' = 2, b_q = 3; removing a, b and c would leave 1 < t, so b and c stay.
    elimination = eliminate({"a": 1.0, "b": 3.0, "c": 3.0, "d": 9.0}, t=2, q=2)

    assert elimination.boundary == pytest.approx(3.0)
    assert elimination.eliminated == {"a"}


# Thesis Table 2.1, normalised once over all four alternatives (thesis §2.4).
NORMALIZED = normalize(
    {
        "a1": {"price": 30.0, "quality": 8.0, "support": 5.0},
        "a2": {"price": 25.0, "quality": 6.0, "support": 7.0},
        "a3": {"price": 20.0, "quality": 10.0, "support": 5.0},
        "a4": {"price": 40.0, "quality": 9.0, "support": 10.0},
    },
    {
        "price": Direction.MINIMIZE,
        "quality": Direction.MAXIMIZE,
        "support": Direction.MAXIMIZE,
    },
)

# Thesis Table 2.3: the weights of E₁, E₂ and E₃, unchanged in every iteration.
THESIS_WEIGHTS = [
    {"price": 0.3, "quality": 0.2, "support": 0.5},
    {"price": 0.7, "quality": 0.2, "support": 0.1},
    {"price": 0.1, "quality": 0.4, "support": 0.5},
]


# Thesis Table 2.11 with t = 1, q = 1: Borda totals of the active alternatives, and who goes.
TABLE_2_11 = [
    ({"a1": 1.0, "a2": 4.0, "a3": 7.0, "a4": 6.0}, {"a1"}),
    ({"a2": 1.0, "a3": 4.0, "a4": 4.0}, {"a2"}),
    ({"a3": 1.0, "a4": 2.0}, {"a3"}),
]


def test_thesis_example_eliminates_a1_then_a2_then_a3_as_in_table_2_11() -> None:
    active = set(NORMALIZED)
    for expected_totals, expected_eliminated in TABLE_2_11:
        rows = {alternative: NORMALIZED[alternative] for alternative in active}
        totals = borda([ranking_from_results(wsm(rows, weights)) for weights in THESIS_WEIGHTS])
        elimination = eliminate(totals, t=1, q=1)

        assert totals == pytest.approx(expected_totals)
        assert elimination.eliminated == expected_eliminated
        active -= elimination.eliminated

    assert active == {"a4"}


def test_copeland_compares_c_first_and_separates_a_tie_in_c_by_b() -> None:
    # Lowest first: z, x, y, w. q' = 2 gives b_q = x = (0, 2.0); y ties x in C but not in B,
    # and w has the lowest B but the highest C.
    results = {
        "w": CopelandResult(c=2, b=1.0),
        "x": CopelandResult(c=0, b=2.0),
        "y": CopelandResult(c=0, b=3.0),
        "z": CopelandResult(c=-2, b=6.0),
    }

    elimination = eliminate(results, t=1, q=2)

    assert isinstance(elimination.boundary, CopelandResult)
    assert elimination.boundary.c == 0
    assert elimination.boundary.b == pytest.approx(2.0)
    assert elimination.eliminated == {"x", "z"}


@pytest.mark.parametrize(
    "tied_total",
    [pytest.param(2.0, id="exact"), pytest.param(2.0000000005, id="within-tolerance")],
)
def test_copeland_results_tied_in_both_c_and_b_are_eliminated_together(
    tied_total: float,
) -> None:
    results = {
        "x": CopelandResult(c=2, b=5.0),
        "y": CopelandResult(c=-1, b=2.0),
        "z": CopelandResult(c=-1, b=tied_total),
    }

    elimination = eliminate(results, t=1, q=1)

    assert elimination.eliminated == {"y", "z"}


def test_borda_totals_within_tolerance_of_the_boundary_are_at_the_boundary() -> None:
    elimination = eliminate({"x": 5.0, "y": 2.0, "z": 2.0000000005}, t=1, q=1)

    assert elimination.eliminated == {"y", "z"}


def test_the_input_is_not_mutated() -> None:
    totals = {"x": 5.0, "y": 2.0, "z": 1.0}

    eliminate(totals, t=1, q=1)

    assert totals == {"x": 5.0, "y": 2.0, "z": 1.0}


TOTALS = {"x": 5.0, "y": 2.0, "z": 1.0}


@pytest.mark.parametrize(
    ("group_results", "t", "q", "message"),
    [
        pytest.param(TOTALS, 0, 1, "t must be at least 1", id="t-below-1"),
        pytest.param(TOTALS, 1, 0, "q must be at least 1", id="q-below-1"),
        pytest.param(TOTALS, 3, 1, "3 alternatives remain", id="remaining-equal-t"),
        pytest.param(TOTALS, 4, 1, "3 alternatives remain", id="remaining-below-t"),
        pytest.param({}, 1, 1, "0 alternatives remain", id="empty"),
        pytest.param({**TOTALS, "z": math.nan}, 1, 1, "'z' is not finite", id="nan"),
        pytest.param(
            {"x": CopelandResult(c=1, b=math.inf), "y": CopelandResult(c=-1, b=0.0)},
            1,
            1,
            "'x' is not finite",
            id="copeland-inf",
        ),
        pytest.param({"x": 5.0, "y": CopelandResult(c=-1, b=0.0)}, 1, 1, "mix", id="mixed-kinds"),
    ],
)
def test_invalid_input_is_rejected(
    group_results: dict[str, GroupResult], t: int, q: int, message: str
) -> None:
    with pytest.raises(CoreInputError, match=message):
        eliminate(group_results, t=t, q=q)  # type: ignore[arg-type]
