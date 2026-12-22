import json

import httpx
import pytest

from experiments.face_mesh import ask_face, face_cells, face_mesh, face_questions
from tests.test_recenter_search import fake_provider
from waldofinder.provider import ProviderError
from waldofinder.raster import Raster


def answer(yes=0.8):
    probabilities = dict(yes=yes, no=0.9 - yes, uncertain=0.1)
    label = max(probabilities, key=probabilities.get)
    return dict(
        type="choice", choice=label, confidence=probabilities[label], probabilities=probabilities
    )


def map_answers():
    return {f"{axis}{i}": answer(0.8 if i == 5 else 0.2) for axis in ("x", "y") for i in range(10)}


def test_independent_regions_are_not_renormalized_and_keep_thin_mesh_geometry():
    cells = face_cells((0, 0, 1000, 800), map_answers())
    assert len(cells) == 100
    assert cells[0]["x"] == cells[0]["y"] == 5
    assert abs(cells[0]["local_score"] - 0.64) < 1e-12
    assert sum(c["local_score"] for c in cells) > 1
    assert cells[0]["box"] == (450, 360, 650, 520)


def test_actual_client_batches_twenty_face_questions_and_one_final_question():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        assert len(body["state"][1::2]) == 4
        whole = len(body["questions"]) == 1
        assert body["questions"] == face_questions(whole=whole)
        assert all(
            set(q["criteria"]) == {"yes", "no", "uncertain"} for q in body["questions"].values()
        )
        result = {"face": answer()} if whole else map_answers()
        return httpx.Response(
            200, json=dict(answers=result, id="synthetic", model="canonical", usage={"cost": 0.01})
        )

    provider = fake_provider(handler)
    try:
        ask_face(provider, Raster.blank((1000, 800)))
        ask_face(provider, Raster.blank((40, 32)), whole=True)
        assert [len(c["questions"]) for c in calls] == [20, 1]
    finally:
        provider.client.close()


@pytest.mark.parametrize("cap", range(1, 11))
def test_global_cap_includes_all_maps_and_face_checks_without_retries(cap):
    calls = []

    def evaluate(box, mode, head_box=None):
        calls.append((box, mode, head_box))
        return {"answers": map_answers() if mode == "face_map" else {"face": answer(0.2)}}

    result = face_mesh((3000, 2000), evaluate, max_requests=cap)
    assert len(calls) == result["requests"] == min(cap, 5)
    if cap >= 5:
        assert [c["verdict"] for c in result["candidates"]] == ["reject", "reject"]
        b = result["candidates"][0]["leaf"]["box"]
        assert (b[2] - b[0], b[3] - b[1]) == (120, 80)


def test_acceptance_stops_early_and_transport_error_stays_an_error():
    def evaluate(box, mode, head_box=None):
        return {"answers": map_answers() if mode == "face_map" else {"face": answer()}}

    result = face_mesh((3000, 2000), evaluate)
    assert result["requests"] == 4 and result["stop_reason"] == "accepted_face"

    def failed(*args, **kwargs):
        raise ProviderError("synthetic")

    result = face_mesh((3000, 2000), failed)
    assert result["requests"] == result["errors"] == 1
