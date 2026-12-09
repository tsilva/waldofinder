import pytest

from experiments.priority_search import priority_search
from waldofinder.provider import ProviderError


def answer(decision="present", confidence=0.9):
    return dict(decision=decision, confidence=confidence, reason="synthetic")


@pytest.mark.parametrize("cap", [1, 3, 5, 11])
def test_priority_budget_is_hard_and_errors_consume_it(cap):
    calls = []

    def evaluate(region):
        calls.append(region.id)
        if len(calls) == 2:
            raise ProviderError("synthetic error")
        return answer()

    result = priority_search((800, 600), evaluate, max_requests=cap)
    assert len(calls) == result["requests"] == cap
    assert result["errors"] == int(cap >= 2)
    assert len(calls) == len(set(calls))
    assert result["untested"]


def test_spatial_alternatives_are_visited_before_deeper_refinement():
    calls = []

    def evaluate(region):
        calls.append(region.id)
        return answer(confidence=0.99 if region.id.startswith("root.0.0") else 0.75)

    priority_search((800, 600), evaluate, max_requests=12)
    assert calls[:4] == ["root.0.0", "root.0.1", "root.1.0", "root.1.1"]
    assert [key.rsplit(".", 1)[0] for key in calls[4::2]] == calls[:4]


def test_refinement_retains_positive_parent_when_children_lose_support():
    def evaluate(region):
        if region.id == "root.0.0":
            return answer()
        if region.depth == 2:
            return answer("absent")
        return answer("uncertain", 0.6)

    result = priority_search((800, 600), evaluate)
    assert result["requests"] == 6
    assert result["candidates"] == ["root.0.0"]
    assert result["backoffs"][0]["region"]["id"] == "root.0.0"
    assert not result["untested"]


def test_single_signal_refines_without_ground_truth_input():
    # Only the synthetic callback knows where its target is.
    point = (193, 143)

    def evaluate(region):
        x0, y0, x1, y1 = region.box
        return answer("present" if x0 <= point[0] < x1 and y0 <= point[1] < y1 else "absent")

    result = priority_search((800, 600), evaluate, max_depth=7, min_size=1)
    assert result["errors"] == 0 and len(result["candidates"]) == 1
    final = next(
        row for row in result["observations"] if row["region"]["id"] in result["candidates"]
    )
    assert final["region"]["depth"] == 7
    assert result["requests"] < 50


def test_failed_child_does_not_establish_lost_positive_support():
    def evaluate(region):
        if region.id == "root.0.0":
            return answer()
        if region.depth == 2:
            return answer("absent")
        if region.id.endswith(".0"):
            raise ProviderError("synthetic transport failure")
        return answer("uncertain", 0.6)

    result = priority_search((800, 600), evaluate, max_requests=6)
    assert result["errors"] == 1
    assert result["backoffs"] == []
    assert result["untested"]
    assert result["candidates"] == ["root.0.0"]


def test_best_presence_score_is_selected_within_each_lane():
    calls = []

    def evaluate(region):
        calls.append(region.id)
        confidence = 0.99 if region.id == "root.0.0.1" else 0.75
        return answer(confidence=confidence)

    priority_search((800, 600), evaluate, max_requests=14)
    assert calls[12:14] == ["root.0.0.1.0", "root.0.0.1.1"]
