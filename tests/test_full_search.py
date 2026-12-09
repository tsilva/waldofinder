import hashlib

import pytest

from experiments.full_search import full_search, identity_priority
from experiments.priority_search import presence_score
from tests.test_recenter_search import choice, scan
from tests.test_verify_identity import evidence
from waldofinder.provider import ProviderError


def response(box, mode):
    if mode == "presence":
        return dict(
            decision="present",
            confidence=0.9,
            probabilities={"present": 0.9, "absent": 0.05, "uncertain": 0.05},
        )
    if mode == "scan":
        return scan()
    if mode == "framing":
        return {"answers": {"framing": choice("contained")}}
    row = evidence(lower="consistent")
    row["request_settings"] = {
        "search_image_sha256": hashlib.sha256(f"{box}{mode}".encode()).hexdigest()
    }
    return row


def unconfirmed(box, mode):
    row = response(box, mode)
    if mode.startswith("identity"):
        row["answers"]["identity"] = choice("ambiguous")
        row["answers"]["eyewear"] = choice("unresolved")
    return row


@pytest.mark.parametrize("cap", [1, 5, 14, 50])
def test_every_phase_and_failure_shares_one_hard_cap(cap):
    calls = []

    def evaluate(box, mode):
        calls.append((box, mode))
        if len(calls) % 7 == 0:
            raise ProviderError("synthetic failure")
        return unconfirmed(box, mode)

    result = full_search((3000, 1926), evaluate, max_requests=cap)
    assert result["requests"] == len(calls) <= cap
    assert result["errors"] == len(calls) // 7
    assert all(len(row["attempts"]) == 3 for row in result["verified"])


def test_global_highest_present_probability_wins_even_below_old_threshold():
    count = 0

    def evaluate(box, mode):
        nonlocal count
        if mode != "presence":
            return unconfirmed(box, mode)
        p = [0.2, 0.69, 0.61, 0.4, 0.3, 0.8][count] if count < 6 else 0.1
        count += 1
        return dict(decision="uncertain", confidence=0.95, probabilities={"present": p})

    result = full_search((3000, 1926), evaluate, max_requests=12)
    assert result["discovery"]["expanded"][:2] == ["root.0.1", "root.0.1.1"]
    assert result["discovery"]["rankings"][0]["priority"] == 0.69
    assert result["config"]["discovery_threshold"] is None
    assert result["config"]["discovery_quota"] is None


def test_no_confident_positive_continues_past26_without_pruning_or_false_find():
    def evaluate(box, mode):
        if mode == "presence":
            return dict(
                decision="absent", confidence=0.99, probabilities={"present": 0.01, "absent": 0.99}
            )
        return unconfirmed(box, mode)

    result = full_search((3000, 1926), evaluate)
    assert result["requests"] == 50
    assert result["discovery"]["requests"] > 26
    assert not result["discovery"]["pruned"]
    assert not any(row["accepted"] for row in result["verified"])
    assert result["stop_reason"] == "request_limit"


def test_fresh_search_accepts_only_after_exact_box_identity_pair_and_framing():
    calls = []

    def evaluate(box, mode):
        calls.append((box, mode))
        return response(box, mode)

    result = full_search((3000, 1926), evaluate)
    assert result["requests"] <= 50
    assert result["stop_reason"] == "verified_find"
    item = next(row for row in result["verified"] if row["accepted"])
    checks = [result["observations"][n - 1] for n in item["attempts"]]
    assert [row["mode"] for row in checks] == ["identity", "identity_magnified", "framing"]
    assert all(row["box"] == item["box"] for row in checks)
    assert all(mode == "presence" for _, mode in calls[:4])


def test_failed_verification_deprioritizes_branch_and_resumes_alternatives():
    def evaluate(box, mode):
        if mode == "presence":
            x0, y0, x1, y1 = box
            p = 0.9 if x0 <= 200 < x1 and y0 <= 200 < y1 else 0.6
            return dict(decision="present", confidence=p, probabilities={"present": p})
        row = unconfirmed(box, mode)
        if mode.startswith("identity"):
            row["answers"]["identity"] = choice("other", 0.99)
            row["answers"]["eyewear"] = choice("incompatible", 0.99)
        return row

    result = full_search((3000, 1926), evaluate)
    first = result["verified"][0]
    assert first["identity_verdict"] == "reject" and first["next_priority"] < 0.02
    assert any(not region.startswith("root.0.0") for region in result["discovery"]["expanded"])
    assert result["requests"] == 50


def test_refinement_error_keeps_discovery_box_for_strict_final_checks():
    def evaluate(box, mode):
        if mode == "scan":
            raise ProviderError("synthetic refinement error")
        return response(box, mode)

    result = full_search((3000, 1926), evaluate)
    accepted = next(row for row in result["verified"] if row["accepted"])
    assert accepted["selection"] == "discovery_crop"
    assert result["errors"] >= 1 and result["requests"] <= 50


def test_identity_acceptance_cannot_override_clipped_framing():
    def evaluate(box, mode):
        row = response(box, mode)
        if mode == "framing":
            row["answers"]["framing"] = choice("clipped")
        return row

    result = full_search((3000, 1926), evaluate)
    assert result["verified"] and result["requests"] == 50
    assert all(not row["accepted"] for row in result["verified"])


def test_errors_inherit_priority_and_never_establish_absence():
    def evaluate(box, mode):
        raise ProviderError("synthetic transport error")

    result = full_search((3000, 1926), evaluate)
    assert result["requests"] == result["errors"] == 50
    assert not result["discovery"]["pruned"]
    assert identity_priority([{"status": "error"}], 0.4) == 0.4


def test_presence_ranking_uses_class_probability_and_safe_fallbacks():
    assert (
        presence_score(
            {"decision": "absent", "confidence": 0.9, "probabilities": {"present": 0.07}}
        )
        == 0.07
    )
    assert presence_score({"decision": "present", "confidence": 0.692}) == 0.692
    assert presence_score({"status": "error"}, 0.3) == 0.3


def test_unreadable_identity_features_do_not_demote_a_supported_presence_branch():
    def evaluate(box, mode):
        row = response(box, mode)
        if mode == "presence":
            row.update(
                confidence=0.52, probabilities={"present": 0.52, "absent": 0.2, "uncertain": 0.28}
            )
        if mode.startswith("identity"):
            row["answers"]["identity"] = choice("waldo", 0.42)
            row["answers"]["headwear"] = choice("unresolved", 0.8)
            row["answers"]["lower_clothing"] = choice("unresolved", 0.8)
        return row

    result = full_search((3000, 1926), evaluate)
    assert result["verified"]
    assert all(row["identity_verdict"] == "uncertain" for row in result["verified"])
    assert all(row["next_priority"] == 0.52 for row in result["verified"])
    assert not any(row["accepted"] for row in result["verified"])
    assert result["requests"] == 50
