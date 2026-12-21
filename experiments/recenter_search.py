"""Experimental recenter-then-shrink continuation; no target coordinates as input."""

import base64
import hashlib
import math
import time

import httpx

from waldofinder.provider import (
    DECISION_CRITERIA,
    DECISION_MODEL,
    DECISION_PROMPT,
    REFERENCE_LABEL,
    SEARCH_LABEL,
    ProviderError,
    encode_search_image,
)

VERSION = "waldo-recenter-framing-v1"
PRESENCE = {"type": "choice", "instructions": DECISION_PROMPT, "criteria": DECISION_CRITERIA}
IDENTITY = DECISION_PROMPT + "\nUse the same strongest Waldo candidate for every question.\n"
LOCATION = (
    "Locate the centre of the bounding rectangle of ALL visibly identifiable parts of "
    "that Waldo, including his visible hat, face and shirt. Exclude unrelated people and "
    "do not invent hidden body parts. Divide the SEARCH CROP into five equal {axis} bands "
    "ordered from {direction}. Select the band containing that centre. "
    "Use absent or uncertain if identity or location is not reliably established."
)
FRAMING = {
    "type": "choice",
    "instructions": IDENTITY
    + "Judge framing of that Waldo in the SEARCH CROP. Distinguish occlusion by scene "
    "objects from clipping by the image boundary. A good crop includes ALL his parts "
    "visible in the scene, especially the entire visible hat and face, with margin of "
    "at least 10% of the shorter image dimension between those parts and EVERY image "
    "edge. Do not require hidden parts to be visible. Never infer good framing just "
    "from his face or stripes being present. When an edge cuts through him or leaves "
    "insufficient margin, choose clipped. If you cannot judge, choose uncertain.",
    "criteria": {
        "contained": "Identifiable Waldo and all scene-visible parts have sufficient margin.",
        "clipped": "Waldo is cut by an image edge or has insufficient margin.",
        "absent": "There is no identifiable Waldo in the SEARCH CROP.",
        "uncertain": "Identity, visible extent or margin cannot be established reliably.",
    },
}


def questions(mode):
    if mode == "framing":
        return {"framing": FRAMING}
    if mode != "scan":
        raise ValueError("Unknown recenter question mode")
    result = {"waldo": PRESENCE, "framing": FRAMING}
    for axis, direction in (("x", "left to right"), ("y", "top to bottom")):
        result[axis] = {
            "type": "choice",
            "instructions": IDENTITY
            + LOCATION.format(
                axis="vertical" if axis == "x" else "horizontal", direction=direction
            ),
            "criteria": {
                **{f"band{i}": f"Band {i + 1} of 5, from {direction}." for i in range(5)},
                "absent": "No identifiable Waldo.",
                "uncertain": "Identity or position is ambiguous.",
            },
        }
    return result


def choice_answers(payload, expected):
    answers = payload["answers"]
    if not isinstance(answers, dict) or set(answers) != set(expected):
        raise ValueError("Unexpected answers")
    for name, question in expected.items():
        row = answers[name]
        confidence = row["confidence"]
        if (
            row["type"] != "choice"
            or row["choice"] not in question["criteria"]
            or type(confidence) not in (int, float)
            or not math.isfinite(confidence)
            or not 0 <= confidence <= 1
        ):
            raise ValueError("Invalid choice")
        if "probabilities" in row:
            probabilities = row["probabilities"]
            if (
                not isinstance(probabilities, dict)
                or set(probabilities) != set(question["criteria"])
                or any(
                    type(p) not in (int, float) or not math.isfinite(p) or not 0 <= p <= 1
                    for p in probabilities.values()
                )
                or not math.isclose(sum(probabilities.values()), 1, abs_tol=0.001)
            ):
                raise ValueError("Invalid probabilities")
    return answers


def ask(
    provider,
    image,
    mode,
    *,
    question_set=None,
    version=VERSION,
    search_label=SEARCH_LABEL,
    additional_images=(),
):
    """Use the existing reviewed client's proxy, TLS, references and compact encoding."""
    raw, mime = encode_search_image(image, model=DECISION_MODEL)
    references = provider.decision_references()
    state = []
    for name, label in (
        ("waldo", REFERENCE_LABEL),
        ("wenda", "DISTRACTOR REFERENCE: Wenda, NOT Waldo."),
        ("odlaw", "DISTRACTOR REFERENCE: Odlaw, NOT Waldo."),
        ("search", search_label),
    ):
        data = raw if name == "search" else references[name]
        state.extend(
            [
                label,
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{mime};base64," + base64.b64encode(data).decode("ascii"),
                        "detail": "high" if name == "search" else "auto",
                    },
                },
            ]
        )
    extras = []
    for label, extra in additional_images:
        data, extra_mime = encode_search_image(extra, model=DECISION_MODEL)
        state.extend(
            [
                label,
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{extra_mime};base64,"
                        + base64.b64encode(data).decode("ascii"),
                        "detail": "high",
                    },
                },
            ]
        )
        extras.append(
            dict(label=label, sha256=hashlib.sha256(data).hexdigest(), source_size=list(extra.size))
        )
    body = {
        "model": DECISION_MODEL,
        "state": state,
        "questions": questions(mode) if question_set is None else question_set,
        "provider": {"allow_fallbacks": False, "require_parameters": True},
    }
    began = time.monotonic()
    try:
        response = provider.client.post(
            "https://openrouter.ai/api/alpha/decisions", json=body, headers={"Connection": "close"}
        )
    except httpx.HTTPError:
        raise ProviderError("Decisions transport failed; charge unknown.") from None
    if response.status_code != 200:
        origin = (
            "Agent Vault"
            if response.headers.get("X-Agent-Vault-Decision") in {"blocked", "error"}
            else "OpenRouter"
        )
        raise ProviderError(f"{origin} HTTP {response.status_code}; response body suppressed.")
    payload = {}
    try:
        payload = response.json()
        if not isinstance(payload, dict) or "error" in payload:
            raise ValueError
        answers = choice_answers(payload, body["questions"])
    except (KeyError, TypeError, ValueError):
        metadata = payload if isinstance(payload, dict) else {}
        raise ProviderError(
            "Invalid recenter answer; response body suppressed.",
            metadata.get("id"),
            metadata.get("usage"),
        ) from None
    return {
        "answers": answers,
        "usage": payload.get("usage") or {},
        "generation_id": payload.get("id"),
        "returned_model": payload.get("model"),
        "provider": payload.get("provider"),
        "latency_seconds": round(time.monotonic() - began, 4),
        "request_settings": {
            "prompt_version": version,
            "questions": body["questions"],
            "search_image_sha256": hashlib.sha256(raw).hexdigest(),
            "reference_sha256": {k: hashlib.sha256(v).hexdigest() for k, v in references.items()},
            "image_detail": "high",
            "reference_detail": "auto",
            "connection": "close",
            **({"additional_images": extras} if extras else {}),
        },
    }


def window(center, extent, size):
    """Translate to fit the image without silently truncating a window at the edge."""
    w, h = [min(limit, max(1, round(value))) for value, limit in zip(extent, size, strict=True)]
    x = min(size[0] - w, max(0, round(center[0] - w / 2)))
    y = min(size[1] - h, max(0, round(center[1] - h / 2)))
    return (x, y, x + w, y + h)


def merge_candidates(boxes):
    """Merge overlapping fragments, using geometry only."""
    groups = [tuple(box) for box in boxes]
    while True:
        for i, a in enumerate(groups):
            for j in range(i + 1, len(groups)):
                b = groups[j]
                if max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3]):
                    groups[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    groups.pop(j)
                    break
            else:
                continue
            break
        else:
            return sorted(groups)


def recenter_search(
    size,
    seeds,
    evaluate,
    *,
    max_requests=50,
    max_rounds=14,
    presence_threshold=0.65,
    location_threshold=0.55,
    verify_final=True,
):
    """Reserve final checks and a larger fallback; each callback consumes one call."""
    if (
        not seeds
        or max_requests < (3 if verify_final else 1) * len(seeds)
        or max_rounds < 1
        or not 0 <= presence_threshold <= 1
        or not 0 <= location_threshold <= 1
    ):
        raise ValueError("Insufficient budget for refinement and verification")
    observations, lanes = [], []
    visited = [set() for _ in seeds]
    for seed in seeds:
        x0, y0, x1, y1 = seed
        box = window(((x0 + x1) / 2, (y0 + y1) / 2), ((x1 - x0) * 1.5, (y1 - y0) * 1.5), size)
        lanes.append(dict(seed=seed, box=box, safe=None, safe_history=[], active=True, steps=0))

    def call(lane, box, mode):
        assert len(observations) < max_requests
        try:
            row = {**evaluate(box, mode), "status": "ok"}
        except ProviderError as error:
            row = dict(
                status="error",
                error=str(error),
                usage=error.usage,
                generation_id=error.generation_id,
            )
        row.update(box=box, mode=mode, lane=lane, attempt=len(observations) + 1)
        observations.append(row)
        return row

    verification_options = 2 if max_requests >= 5 * len(lanes) else 1
    if not verify_final:
        verification_options = 0
    refinement_limit = max_requests - 2 * verification_options * len(lanes)
    for _ in range(max_rounds):
        for index, lane in enumerate(lanes):
            if not lane["active"] or len(observations) >= refinement_limit:
                continue
            visited[index].add(lane["box"])
            row = call(index, lane["box"], "scan")
            lane["steps"] += 1
            if row["status"] != "ok":
                lane.update(active=False, stop="request_error")
                continue
            answers = row["answers"]
            present, frame = answers["waldo"], answers["framing"]
            if present["choice"] != "present" or present["confidence"] < presence_threshold:
                lane.update(active=False, stop="presence_not_supported")
                continue
            if frame["choice"] == "contained" and frame["confidence"] >= 0.65:
                lane["safe"] = row
                lane["safe_history"].append(row)
            elif frame["choice"] == "clipped" and lane["safe"] is None and lane["steps"] == 1:
                x0, y0, x1, y1 = lane["box"]
                lane["box"] = window(
                    ((x0 + x1) / 2, (y0 + y1) / 2), ((x1 - x0) * 1.35, (y1 - y0) * 1.35), size
                )
                continue
            else:
                lane.update(active=False, stop="framing_not_supported")
                continue
            if any(
                answers[a]["choice"] not in {f"band{i}" for i in range(5)}
                or answers[a]["confidence"] < location_threshold
                for a in ("x", "y")
            ):
                lane.update(active=False, stop="location_uncertain")
                continue
            x0, y0, x1, y1 = lane["box"]
            w, h = x1 - x0, y1 - y0
            bands = [int(answers[a]["choice"][-1]) for a in ("x", "y")]
            if bands != [2, 2]:
                centre = (x0 + (bands[0] + 0.5) * w / 5, y0 + (bands[1] + 0.5) * h / 5)
                next_box = window(centre, (w, h), size)
                action = "recenter"
            elif min(w, h) > 96:
                next_box = window(
                    ((x0 + x1) / 2, (y0 + y1) / 2), (max(96, w * 0.75), max(96, h * 0.75)), size
                )
                action = "shrink"
            else:
                lane.update(active=False, stop="minimum_size")
                continue
            row["next_action"] = action
            if next_box == lane["box"]:
                lane.update(active=False, stop="image_boundary")
            elif next_box in visited[index]:
                lane.update(active=False, stop="recenter_cycle")
            else:
                lane["box"] = next_box

    verified = []
    for index, lane in enumerate(lanes):
        if not verify_final or lane["safe"] is None:
            continue
        # Re-check the exact saved box, never a new untested display margin.
        box = lane["safe"]["box"]
        options = [box]

        def area(b):
            return (b[2] - b[0]) * (b[3] - b[1])

        larger = [row["box"] for row in lane["safe_history"] if area(row["box"]) > area(box)]
        if verification_options > 1 and larger:
            options.append(min(larger, key=area))
        for box in options:
            presence = call(index, box, "presence")
            framing = call(index, box, "framing")
            accepted = (
                presence["status"] == framing["status"] == "ok"
                and presence["decision"] == "present"
                and presence["confidence"] >= 0.7
                and framing["answers"]["framing"]["choice"] == "contained"
                and framing["answers"]["framing"]["confidence"] >= 0.65
            )
            verified.append(
                dict(
                    lane=index,
                    box=box,
                    accepted=accepted,
                    presence_attempt=presence["attempt"],
                    framing_attempt=framing["attempt"],
                )
            )
            if accepted:
                break
    return dict(
        requests=len(observations), observations=observations, lanes=lanes, verified=verified
    )
