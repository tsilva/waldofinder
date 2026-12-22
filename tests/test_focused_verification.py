import base64
import hashlib
import json
from io import BytesIO

import httpx
import pytest

from experiments.focused_verification import CONTEXT, HEAD, focus_box, questions, verdict, verify
from tests.test_recenter_search import choice, fake_provider
from waldofinder.raster import Raster


def evidence():
    return {
        "answers": {
            "identity": choice("waldo"),
            "face": choice("supports"),
            "glasses": choice("matches"),
            "binding": choice("same"),
            "hat": choice("unknown", 0.99),
            "clothing": choice("unknown", 0.99),
        }
    }


def test_occluded_clothes_are_neutral_when_face_and_glasses_are_supported():
    assert verdict(evidence()) == "accept"


@pytest.mark.parametrize("name", ["face", "glasses", "hat", "clothing"])
def test_clear_readable_contradiction_vetoes_identity(name):
    row = evidence()
    row["answers"][name] = choice("contradicts")
    assert verdict(row) == "reject"


def test_unreadable_face_or_wrong_head_focus_cannot_force_acceptance_or_absence():
    row = evidence()
    row["answers"]["face"] = choice("unknown")
    assert verdict(row) == "uncertain"
    row["answers"]["identity"] = choice("non_waldo")
    row["answers"]["binding"] = choice("wrong")
    assert verdict(row) == "uncertain"
    assert verdict({"status": "error"}) == "error"


def test_model_bands_generate_head_window_without_annotation_coordinates():
    box = focus_box((308, 396), {"x": choice("band2"), "y": choice("band2")})
    assert box == (92, 119, 215, 277)
    assert focus_box((308, 396), {"x": choice("unknown"), "y": choice("band2")}) is None


def test_actual_client_sends_five_labeled_images_and_records_both_search_hashes():
    def handler(request):
        body = json.loads(request.content)
        assert body["questions"] == questions()
        assert body["state"][6] == CONTEXT and body["state"][8] == HEAD
        images = body["state"][1::2]
        assert len(images) == 5
        assert [p["image_url"]["detail"] for p in images] == ["auto"] * 3 + ["high"] * 2
        sizes = [
            Raster.open(BytesIO(base64.b64decode(p["image_url"]["url"].split(",")[1]))).size
            for p in images
        ]
        assert sizes[-2:] == [(308, 396), (123, 158)]
        row = evidence()
        row.update(id="synthetic", model="canonical", usage={"cost": 0.01})
        return httpx.Response(200, json=row)

    provider = fake_provider(handler)
    try:
        row = verify(provider, Raster.blank((308, 396)), Raster.blank((123, 158)))
        assert row["request_settings"]["additional_images"][0]["label"] == HEAD
        assert len(row["request_settings"]["additional_images"][0]["sha256"]) == len(
            hashlib.sha256().hexdigest()
        )
        assert verdict(row) == "accept"
    finally:
        provider.client.close()
