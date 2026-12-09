"""Global best-first tree search, recentering and strict final identity checks."""

import heapq
import math
from dataclasses import asdict
from itertools import count

from experiments.priority_search import presence_score
from experiments.recenter_search import recenter_search
from experiments.verify_identity import GATE_VERSION, multiview_verdict
from waldofinder.geometry import Region
from waldofinder.provider import ProviderError

VERSION = "waldo-best-first-recenter-identity-v3"


def identity_priority(rows, default):
    """Weakest identity support: a heuristic rank, not a calibrated posterior."""

    def score(answer, label):
        value = (answer.get("probabilities") or {}).get(label)
        if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1:
            return value
        confidence = answer.get("confidence")
        if type(confidence) in (int, float) and math.isfinite(confidence) and 0 <= confidence <= 1:
            return confidence if answer.get("choice") == label else 1 - confidence
        return 0.5

    signals = []
    for row in rows:
        if row["status"] != "ok":
            continue
        answers = row["answers"]
        signals.append(
            min(
                score(answers["identity"], "waldo"),
                score(answers["eyewear"], "round_glasses"),
                max(
                    score(answers["headwear"], "bobble_hat"),
                    score(answers["lower_clothing"], "consistent"),
                ),
            )
        )
    return min(signals) if signals else default


def full_search(
    size,
    evaluate,
    *,
    max_requests=50,
    max_depth=10,
    min_size=96,
    candidate_size=320,
    max_recenter_requests=3,
):
    """Expand the strongest node; no confidence cutoff or fixed discovery quota."""
    if (
        max_requests < 1
        or max_depth < 2
        or min_size < 1
        or candidate_size < min_size
        or max_recenter_requests < 0
    ):
        raise ValueError("Invalid best-first search settings")
    observations, verified, refinements = [], [], []
    frontier, pending, terminals, expanded, rankings = [], [], [], [], []
    sequence = count()
    checked_boxes = {}

    def remaining():
        return max_requests - len(observations)

    def invoke(box, mode, **metadata):
        assert remaining() > 0
        try:
            row = {**evaluate(box, mode), "status": "ok"}
        except ProviderError as error:
            row = dict(
                status="error",
                error=str(error),
                usage=error.usage,
                generation_id=error.generation_id,
            )
        row.update(attempt=len(observations) + 1, box=tuple(box), mode=mode, **metadata)
        observations.append(row)
        return row

    def request(box, mode):
        row = invoke(box, mode)
        if row["status"] == "error":
            raise ProviderError(row["error"], row["generation_id"], row["usage"])
        return row

    def push(region, row, priority, expand_only=False):
        heapq.heappush(
            frontier, (-priority, region.depth, next(sequence), region, row, expand_only)
        )

    def observe(region, parent_priority=0.5):
        row = invoke(
            region.padded(size, 0.08), "presence", region_id=region.id, region=asdict(region)
        )
        push(region, row, presence_score(row, parent_priority))

    root = Region("root", (0, 0, *size))
    coarse = [child for half in (root.split() or [root]) for child in (half.split() or [half])]
    for index, region in enumerate(coarse):
        if not remaining():
            pending.extend(asdict(r) for r in coarse[index:])
            break
        observe(region)

    while frontier and remaining():
        negative_priority, _, _, region, node_row, expand_only = heapq.heappop(frontier)
        priority = -negative_priority
        children = region.split()
        expandable = (
            bool(children)
            and region.depth < max_depth
            and max(region.width, region.height) > min_size
        )
        rankings.append(
            dict(
                region=region.id, priority=priority, remaining=remaining(), expand_only=expand_only
            )
        )
        # Geometry establishes when to inspect identity, never a probability cutoff.
        eligible = (
            max(region.width, region.height) <= candidate_size or not expandable or remaining() <= 5
        )
        if eligible and not expand_only and remaining() >= 3:
            reserve_for_alternatives = 2 if frontier and remaining() >= 6 else 0
            allowance = max(
                0, min(max_recenter_requests, remaining() - 3 - reserve_for_alternatives)
            )
            box = tuple(node_row["box"])
            selection = "discovery_crop"
            if allowance:
                refinement = recenter_search(
                    size,
                    [box],
                    request,
                    max_requests=allowance,
                    max_rounds=allowance,
                    presence_threshold=0.0,
                    location_threshold=0.35,
                    verify_final=False,
                )
                refinements.append(refinement)
                safe = refinement["lanes"][0]["safe"]
                if safe:
                    box, selection = tuple(safe["box"]), "last_supported_recenter_crop"
            if box in checked_boxes:
                check = checked_boxes[box]
            else:
                native = invoke(box, "identity", region_id=region.id)
                enlarged = invoke(box, "identity_magnified", region_id=region.id)
                framing = invoke(box, "framing", region_id=region.id)
                identity = multiview_verdict([native, enlarged])
                framed = (
                    framing["status"] == "ok"
                    and framing["answers"]["framing"]["choice"] == "contained"
                    and framing["answers"]["framing"]["confidence"] >= 0.65
                )
                feedback = identity_priority([native, enlarged], priority)
                next_priority = priority
                if identity == "reject":
                    next_priority = min(priority, feedback)
                elif identity == "accept":
                    next_priority = max(priority, feedback)
                check = dict(
                    candidate=len(verified),
                    discovery_region=region.id,
                    box=box,
                    selection=selection,
                    identity_verdict=identity,
                    framing_passed=framed,
                    accepted=identity == "accept" and framed,
                    attempts=[native["attempt"], enlarged["attempt"], framing["attempt"]],
                    next_priority=next_priority,
                )
                checked_boxes[box] = check
                verified.append(check)
            if check["accepted"]:
                break
            # Uncertainty/errors do not contradict presence. Rejected identity
            # can lower the rank; the next action is expansion, not another check.
            if expandable:
                push(region, node_row, check["next_priority"], expand_only=True)
            else:
                terminals.append(dict(region=asdict(region), reason="unverified_terminal"))
            continue
        if not expandable:
            terminals.append(dict(region=asdict(region), reason="insufficient_verification_budget"))
            continue
        expanded.append(region.id)
        for index, child in enumerate(children):
            if not remaining():
                pending.extend(asdict(r) for r in children[index:])
                break
            observe(child, priority)

    untested = [
        dict(**asdict(entry[3]), priority=-entry[0], expand_only=entry[5])
        for entry in sorted(frontier)
    ] + pending
    presence = [row for row in observations if row["mode"] == "presence"]
    found = any(row["accepted"] for row in verified)
    stop = "verified_find" if found else "request_limit" if not remaining() else "tree_exhausted"
    return dict(
        requests=len(observations),
        errors=sum(row["status"] == "error" for row in observations),
        observations=observations,
        verified=verified,
        stop_reason=stop,
        discovery=dict(
            requests=len(presence),
            observations=presence,
            candidates=[r["discovery_region"] for r in verified],
            expanded=expanded,
            rankings=rankings,
            untested=untested,
            pruned=[],
        ),
        refinement=dict(requests=sum(r["mode"] == "scan" for r in observations), runs=refinements),
        unselected_candidates=[r["id"] for r in untested],
        unresolved_terminals=terminals,
        config=dict(
            version=VERSION,
            identity_gate=GATE_VERSION,
            max_requests=max_requests,
            max_depth=max_depth,
            min_size=min_size,
            candidate_size=candidate_size,
            max_recenter_requests=max_recenter_requests,
            discovery_threshold=None,
            discovery_quota=None,
            uncertain_priority="preserve",
        ),
    )
