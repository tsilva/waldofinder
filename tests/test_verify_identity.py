import json

import httpx
import pytest

from experiments.verify_identity import (
    LABEL,
    VERSION,
    head_view,
    magnify,
    multiview_verdict,
    questions,
    verdict,
    verify,
)
from tests.test_recenter_search import choice, fake_provider
from waldofinder.raster import Raster


def evidence(identity="waldo", eyewear="round_glasses", headwear="bobble_hat", lower="unresolved"):
    return {
        "answers": {
            "identity": choice(identity),
            "eyewear": choice(eyewear),
            "headwear": choice(headwear),
            "lower_clothing": choice(lower),
        }
    }


def test_hidden_lower_body_does_not_reject_a_visibly_supported_identity():
    assert verdict(evidence()) == "accept"


@pytest.mark.parametrize("feature", ["eyewear", "headwear", "lower_clothing"])
def test_readable_contradiction_overrides_a_positive_identity_claim(feature):
    row = evidence()
    row["answers"][feature] = choice("incompatible")
    assert verdict(row) == "reject"


@pytest.mark.parametrize("feature", ["eyewear", "headwear"])
def test_unreadable_features_abstain_rather_than_accept_or_claim_absence(feature):
    row = evidence()
    row["answers"][feature] = choice("unresolved")
    assert verdict(row) == "uncertain"


@pytest.mark.parametrize("identity", ["wenda", "odlaw", "other", "none"])
def test_other_identities_reject_even_with_shared_glasses_and_hat(identity):
    assert verdict(evidence(identity=identity)) == "reject"


def test_low_identity_confidence_and_request_errors_do_not_count_as_absence():
    row = evidence()
    row["answers"]["identity"]["confidence"] = 0.5
    assert verdict(row) == "uncertain"
    assert verdict({"status": "error"}) == "error"


def test_head_focus_uses_model_bands_with_source_pixel_floors_and_clamped_bounds():
    image = Raster.blank((104, 247))
    focused, box = head_view(image, {"x": choice("band4"), "y": choice("band0")})
    assert focused.size == (64, 148)
    assert box[2] == 104 and box[1] == 0
    assert head_view(image, {"x": choice("unresolved"), "y": choice("band0")}) is None
    assert magnify(focused).size == (192, 444)


def test_actual_client_receives_custom_identity_questions_and_neutral_search_label():
    def handler(request):
        payload = json.loads(request.content)
        assert payload["questions"] == questions(locate=True)
        assert payload["state"][-2] == LABEL
        assert len(payload["state"]) == 8
        row = evidence()
        row["answers"].update(x=choice("band2"), y=choice("band1"))
        row.update(id="synthetic", model="canonical", usage={"cost": 0.01})
        return httpx.Response(200, json=row)

    provider = fake_provider(handler)
    try:
        row = verify(provider, Raster.blank((104, 247)), locate=True)
        assert row["request_settings"]["prompt_version"] == VERSION
        assert verdict(row) == "accept"
    finally:
        provider.client.close()


def test_multiview_requires_features_on_both_views_and_preserves_abstention():
    a, b = evidence(), evidence()
    for row, sha in ((a, "first"), (b, "second")):
        row["request_settings"] = {"search_image_sha256": sha}
        row["answers"]["identity"]["confidence"] = 0.5
    assert multiview_verdict([a, b]) == "accept"
    b["answers"]["eyewear"] = choice("unresolved")
    assert multiview_verdict([a, b]) == "uncertain"
    b["answers"]["eyewear"] = choice("incompatible")
    assert multiview_verdict([a, b]) == "reject"
    b["request_settings"] = a["request_settings"]
    with pytest.raises(ValueError, match="distinct"):
        multiview_verdict([a, b])
    assert multiview_verdict([a, {"status": "error"}]) == "error"


def test_multiview_allows_occluded_hat_with_glasses_and_linked_blue_trousers():
    rows = [evidence(headwear="unresolved", lower="consistent") for _ in range(2)]
    for i, row in enumerate(rows):
        row["request_settings"] = {"search_image_sha256": str(i)}
    assert multiview_verdict(rows) == "accept"
    rows[1]["answers"]["lower_clothing"] = choice("unresolved")
    assert multiview_verdict(rows) == "uncertain"
