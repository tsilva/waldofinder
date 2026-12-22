import base64
import hashlib
import json
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest

from experiments.recenter_search import ask, merge_candidates, questions, recenter_search, window
from waldofinder.provider import ProviderError
from waldofinder.raster import Raster


def choice(value, confidence=0.9):
    return {"type": "choice", "choice": value, "confidence": confidence}


def scan(x="band2", framing="contained"):
    return {
        "answers": {
            "waldo": choice("present"),
            "x": choice(x),
            "y": choice("band2"),
            "framing": choice(framing),
        }
    }


def test_recenters_at_same_size_before_shrinking_and_verifies_exact_safe_box():
    calls = []

    def evaluate(box, mode):
        calls.append((box, mode))
        if mode == "presence":
            return {"decision": "present", "confidence": 0.9}
        if mode == "framing":
            return {"answers": {"framing": choice("contained")}}
        return scan(x="band3" if len(calls) == 1 else "band2")

    result = recenter_search((1000, 800), [(300, 300, 500, 500)], evaluate, max_rounds=3)
    a, b, c = [box for box, _ in calls[:3]]
    assert b[0] > a[0] and b[2] - b[0] == a[2] - a[0]
    assert c[2] - c[0] < b[2] - b[0]
    assert calls[-2:] == [(c, "presence"), (c, "framing")]
    assert result["verified"][0]["accepted"]


@pytest.mark.parametrize("cap", [9, 11, 50])
def test_global_budget_includes_final_checks(cap):
    calls = []

    def evaluate(box, mode):
        calls.append((box, mode))
        if mode == "presence":
            return {"decision": "present", "confidence": 0.9}
        if mode == "framing":
            return {"answers": {"framing": choice("contained")}}
        return scan(x="band3")

    result = recenter_search(
        (10000, 8000), [(3000, 3000, 3200, 3200)] * 3, evaluate, max_requests=cap
    )
    assert len(calls) == result["requests"] <= cap
    assert sum(mode == "presence" for _, mode in calls) == 3
    assert sum(mode == "framing" for _, mode in calls) == 3


def test_clipped_shrink_backs_off_to_safe_crop_and_failed_verification_rejects_it():
    calls = []

    def evaluate(box, mode):
        calls.append((box, mode))
        if mode == "presence":
            raise ProviderError("synthetic verification error")
        if mode == "framing":
            return {"answers": {"framing": choice("contained")}}
        return scan(framing="contained" if len(calls) == 1 else "clipped")

    result = recenter_search((1000, 800), [(300, 300, 500, 500)], evaluate)
    assert len(calls) == 4
    assert result["verified"][0]["box"] == calls[0][0]
    assert not result["verified"][0]["accepted"]
    assert result["observations"][-2]["status"] == "error"


def test_absence_does_not_produce_a_final_candidate():
    def evaluate(box, mode):
        row = scan()
        row["answers"]["waldo"] = choice("absent")
        return row

    result = recenter_search((1000, 800), [(300, 300, 500, 500)], evaluate)
    assert result["requests"] == 1
    assert result["verified"] == []


def test_geometry_merges_overlapping_fragments_and_preserves_edge_window_size():
    assert merge_candidates([(0, 0, 10, 10), (9, 0, 20, 10), (19, 0, 30, 10), (40, 0, 50, 10)]) == [
        (0, 0, 30, 10),
        (40, 0, 50, 10),
    ]
    assert window((99, 79), (30, 20), (100, 80)) == (70, 60, 100, 80)


def fake_provider(handler):
    stream = BytesIO()
    Raster.blank((12, 20), "white").save(stream, format="WEBP")
    raw = stream.getvalue()
    return SimpleNamespace(
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        decision_references=lambda: {key: raw for key in ("waldo", "wenda", "odlaw")},
    )


def test_actual_experimental_payload_uses_four_labeled_images_and_validates_choices():
    def handler(request):
        assert request.url.path == "/api/alpha/decisions"
        assert request.headers["Connection"] == "close"
        body = json.loads(request.content)
        assert body["questions"] == questions("scan")
        images = body["state"][1::2]
        assert len(images) == 4
        assert [p["image_url"]["detail"] for p in images] == ["auto"] * 3 + ["high"]
        raw = base64.b64decode(images[-1]["image_url"]["url"].split(",")[1])
        assert Raster.open(BytesIO(raw)).size == (100, 80)
        response = scan()
        response.update(id="synthetic", model="canonical", usage={"cost": 0.01})
        return httpx.Response(200, json=response)

    provider = fake_provider(handler)
    try:
        row = ask(provider, Raster.blank((100, 80)), "scan")
        assert row["usage"]["cost"] == 0.01
        assert len(row["request_settings"]["reference_sha256"]) == 3
        assert len(row["request_settings"]["search_image_sha256"]) == len(
            hashlib.sha256().hexdigest()
        )
    finally:
        provider.client.close()


@pytest.mark.parametrize("bad", ["missing", "nan", "probabilities"])
def test_invalid_typed_answers_preserve_usage_and_suppress_body(bad):
    payload = scan()
    payload.update(id="synthetic", usage={"cost": 0.01}, private="must never appear")
    if bad == "missing":
        del payload["answers"]["y"]
    elif bad == "nan":
        payload["answers"]["y"]["confidence"] = True
    else:
        payload["answers"]["y"]["probabilities"] = {"band2": 1}
    provider = fake_provider(lambda request: httpx.Response(200, json=payload))
    try:
        with pytest.raises(ProviderError) as caught:
            ask(provider, Raster.blank((100, 80)), "scan")
        assert "must never appear" not in str(caught.value)
        assert caught.value.usage == {"cost": 0.01}
    finally:
        provider.client.close()


def test_gateway_error_is_countable_without_exposing_response_body():
    provider = fake_provider(
        lambda request: httpx.Response(
            502, text="private response", headers={"X-Agent-Vault-Decision": "error"}
        )
    )
    try:
        with pytest.raises(ProviderError, match="Agent Vault HTTP 502") as caught:
            ask(provider, Raster.blank((100, 80)), "framing")
        assert "private response" not in str(caught.value)
    finally:
        provider.client.close()


def test_budget_reserves_both_checks_for_all_larger_fallbacks():
    scans = 0

    def evaluate(box, mode):
        nonlocal scans
        if mode == "presence":
            return {"decision": "absent", "confidence": 0.9}
        if mode == "framing":
            return {"answers": {"framing": choice("contained")}}
        scans += 1
        # Alternate recentering and occasional shrink steps in every lane.
        return scan(x="band2" if scans % 12 < 3 else "band3")

    result = recenter_search((100000, 80000), [(30000, 30000, 30600, 30600)] * 3, evaluate)
    assert result["requests"] == 50
    assert len(result["verified"]) == 6
    assert not any(row["accepted"] for row in result["verified"])
    assert all(row["presence_attempt"] < row["framing_attempt"] for row in result["verified"])


def test_relaxed_exploration_does_not_relax_final_verification():
    def evaluate(box, mode):
        if mode == "presence":
            return {"decision": "present", "confidence": 0.6}
        if mode == "framing":
            return {"answers": {"framing": choice("contained")}}
        row = scan()
        row["answers"]["waldo"]["confidence"] = 0.5
        row["answers"]["x"]["confidence"] = 0.4
        return row

    result = recenter_search(
        (1000, 800),
        [(300, 300, 500, 500)],
        evaluate,
        max_rounds=1,
        presence_threshold=0.4,
        location_threshold=0.35,
    )
    assert result["lanes"][0]["safe"] is not None
    assert not result["verified"][0]["accepted"]


def test_position_oscillation_stops_without_rebilling_an_identical_scan():
    calls = []

    def evaluate(box, mode):
        calls.append((box, mode))
        if mode == "presence":
            return {"decision": "present", "confidence": 0.9}
        if mode == "framing":
            return {"answers": {"framing": choice("contained")}}
        return scan(x="band3" if len(calls) == 1 else "band1")

    result = recenter_search((1000, 800), [(300, 300, 500, 500)], evaluate)
    assert result["requests"] == 4
    assert result["lanes"][0]["stop"] == "recenter_cycle"
    assert len({box for box, mode in calls if mode == "scan"}) == 2
