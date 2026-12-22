import json

import httpx
import pytest

from experiments.band_search import band_search, map_location, map_questions, ranked_cells
from tests.test_focused_verification import evidence
from tests.test_recenter_search import choice, fake_provider
from waldofinder.provider import ProviderError
from waldofinder.raster import Raster


def locations(x=2, y=2, bands=5):
    return {
        "answers": {
            axis: {
                **choice(f"band{selected}", 0.6),
                "probabilities": {
                    **{
                        f"band{i}": 0.6 if i == selected else 0.32 / (bands - 1)
                        for i in range(bands)
                    },
                    "unknown": 0.08,
                },
            }
            for axis, selected in (("x", x), ("y", y))
        }
    }


def test_ranking_combines_both_marginals_retains_unknown_mass_and_pads_boundaries():
    ranked = ranked_cells((100, 200, 1100, 1000), locations(4, 0)["answers"], 0.5)
    assert len(ranked) == 25
    assert ranked[0] == dict(x=4, y=0, local_score=0.36, score=0.18, box=(700, 200, 1100, 520))
    assert abs(sum(c["score"] for c in ranked) - 0.5 * 0.92**2) < 1e-10


def test_full_scene_first_and_both_root_alternatives_expand_before_focused_verification():
    calls = []

    def evaluate(box, mode, head_box=None):
        calls.append((box, mode, head_box))
        return evidence() if mode == "head_context" else locations()

    result = band_search((3000, 2000), evaluate)
    assert result["requests"] == 6 and result["stop_reason"] == "accepted_identity"
    assert [c[1] for c in calls] == ["bands"] * 3 + ["head_location"] * 2 + ["head_context"]
    assert calls[0][0] == (0, 0, 3000, 2000)
    context, _, head = calls[-1]
    assert (context[2] - context[0], context[3] - context[1]) == (480, 320)
    assert context[0] <= head[0] < head[2] <= context[2]
    assert context[1] <= head[1] < head[3] <= context[3]


def test_uncertainty_tries_next_candidate_with_nine_calls_and_no_threshold_pruning():
    def evaluate(box, mode, head_box=None):
        if mode != "head_context":
            return locations()
        row = evidence()
        row["answers"]["face"] = choice("unknown")
        return row

    result = band_search((2828, 1828), evaluate)
    assert result["requests"] == 9 and len(result["candidates"]) == 2
    assert all(c["verdict"] == "uncertain" for c in result["candidates"])
    assert result["stop_reason"] == "candidate_limit"


@pytest.mark.parametrize("bands", [5, 10])
def test_global_caps_include_localization_checks_and_errors_without_retries(bands):
    for cap in range(1, 11):
        calls = []

        def evaluate(box, mode, head_box=None):
            calls.append(mode)
            if mode == "head_context":
                raise ProviderError("synthetic request error")
            return locations(bands=bands if mode == "bands" else 5)

        result = band_search((3000, 2000), evaluate, max_requests=cap, bands_per_axis=bands)
        assert result["requests"] == len(calls) <= cap
        if cap >= 6:
            assert result["errors"] == 1 and calls[-1] == "head_context"


def test_unknown_location_abstains_and_missing_distributions_are_errors():
    def evaluate(box, mode, head_box=None):
        row = locations()
        if mode == "head_location":
            row["answers"]["x"]["choice"] = "unknown"
        return row

    result = band_search((3000, 2000), evaluate)
    assert result["requests"] == 5
    assert all(c["verdict"] == "unlocalized" for c in result["candidates"])
    result = band_search((3000, 2000), lambda *args, **kwargs: {"answers": {"x": choice("band2")}})
    assert result["stop_reason"] == "request_error" and result["errors"] == 1


def test_ten_band_grid_preserves_call_count_and_two_cell_margin_with_fixed_head_questions():
    calls = []

    def evaluate(box, mode, head_box=None):
        calls.append(mode)
        if mode == "head_context":
            return evidence()
        return locations(6, 4, 10) if mode == "bands" else locations()

    result = band_search((3000, 2000), evaluate, bands_per_axis=10)
    assert result["requests"] == 6 and len(result["maps"][0]["cells"]) == 100
    box = result["candidates"][0]["leaf"]["box"]
    assert (box[2] - box[0], box[3] - box[1]) == (120, 80)
    assert calls == ["bands"] * 3 + ["head_location"] * 2 + ["head_context"]
    head = result["candidates"][0]["head_history"][-1]
    assert box[0] <= head[0] < head[2] <= box[2]
    assert box[1] <= head[1] < head[3] <= box[3]


def test_ten_band_actual_request_has_eleven_choices_per_axis_and_no_extra_model_calls():
    def handler(request):
        body = json.loads(request.content)
        assert body["questions"] == map_questions(10)
        for question in body["questions"].values():
            assert len(question["criteria"]) == 11
            assert "10 equal bands" in question["instructions"]
        assert len(body["state"][1::2]) == 4
        row = locations(8, 7, 10)
        row.update(id="synthetic", model="canonical", usage={"cost": 0.01})
        return httpx.Response(200, json=row)

    provider = fake_provider(handler)
    try:
        row = map_location(provider, Raster.blank((3000, 2000)), bands=10)
        assert row["answers"]["x"]["choice"] == "band8"
        assert row["request_settings"]["prompt_version"] == "waldo-row-column-location-10-v1"
    finally:
        provider.client.close()
