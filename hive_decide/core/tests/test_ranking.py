import pytest

from hive_decide.core.errors import CoreInputError
from hive_decide.core.ranking import Ranking, ranking_from_results


def test_ties_are_anchored_on_the_first_result_of_each_group() -> None:
    ranking = ranking_from_results({"a": 0.7000000012, "b": 0.7000000006, "c": 0.7000000000})

    assert ranking.groups == (frozenset({"a", "b"}), frozenset({"c"}))


def test_a_tie_in_the_middle_shares_the_average_of_its_positions() -> None:
    ranking = ranking_from_results({"a": 0.9, "b": 0.5, "c": 0.5, "d": 0.1})

    assert ranking.groups == (frozenset({"a"}), frozenset({"b", "c"}), frozenset({"d"}))
    assert ranking.positions() == {"a": 1.0, "b": 2.5, "c": 2.5, "d": 4.0}


def test_distinct_results_give_one_alternative_per_place_higher_first() -> None:
    ranking = ranking_from_results({"a": 0.2, "b": 0.8, "c": 0.5})

    assert ranking.groups == (frozenset({"b"}), frozenset({"c"}), frozenset({"a"}))
    assert ranking.positions() == {"b": 1.0, "c": 2.0, "a": 3.0}


def test_equal_results_tie_every_alternative_in_the_middle_place() -> None:
    ranking = ranking_from_results({"a": 0.4, "b": 0.4, "c": 0.4, "d": 0.4})

    assert ranking.groups == (frozenset({"a", "b", "c", "d"}),)
    assert ranking.positions() == {"a": 2.5, "b": 2.5, "c": 2.5, "d": 2.5}


def test_a_ranking_needs_at_least_one_group() -> None:
    with pytest.raises(CoreInputError, match="no groups"):
        Ranking(())


def test_a_ranking_rejects_an_empty_group() -> None:
    with pytest.raises(CoreInputError, match="empty"):
        Ranking((frozenset({"a"}), frozenset()))


def test_a_ranking_rejects_an_alternative_in_two_groups() -> None:
    with pytest.raises(CoreInputError, match="'a'"):
        Ranking((frozenset({"a", "b"}), frozenset({"a"})))


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_results_must_be_finite(bad: float) -> None:
    with pytest.raises(CoreInputError, match="'b'"):
        ranking_from_results({"a": 0.5, "b": bad})


def test_no_results_give_no_ranking() -> None:
    with pytest.raises(CoreInputError, match="No results"):
        ranking_from_results({})


def test_a_ranking_lists_all_its_alternatives() -> None:
    ranking = Ranking((frozenset({"a"}), frozenset({"b", "c"})))

    assert ranking.alternatives == frozenset({"a", "b", "c"})
