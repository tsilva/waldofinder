"""Experimental priority refinement with four spatially distinct search lanes.

The callback evaluates a Region using the normal provider. Ground truth is never
an input. Each evaluation, including a cached answer or error, consumes budget.
"""

import heapq
import math
import time
from dataclasses import asdict

from waldofinder.geometry import Region
from waldofinder.provider import ProviderError


def presence_score(row, default=0.5):
    """Rank by P(present), not confidence in whichever class was chosen."""
    value = (row.get("probabilities") or {}).get("present")
    if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1:
        return value
    confidence = row.get("confidence")
    if type(confidence) in (int, float) and math.isfinite(confidence) and 0 <= confidence <= 1:
        if row.get("decision") == "present":
            return confidence
        if row.get("decision") == "absent":
            return 1 - confidence
    return default


def priority_search(
    size,
    evaluate,
    *,
    max_requests=50,
    max_depth=9,
    min_size=96,
    threshold=0.7,
    on_event=None,
):
    if max_requests < 1 or max_depth < 2 or min_size < 1 or not 0 <= threshold <= 1:
        raise ValueError("Invalid priority search limits")
    began = time.monotonic()
    root = Region("root", (0, 0, *size))
    coarse = [child for half in (root.split() or [root]) for child in (half.split() or [half])]
    lanes = [[] for _ in coarse]
    observations, pruned, backoffs, unchecked = [], [], [], []
    positives = {}

    def emit(kind, **data):
        if on_event:
            on_event(kind, data)

    def positive(row):
        return (
            row["status"] == "ok"
            and row["decision"] == "present"
            and row["confidence"] >= threshold
        )

    def negative(row):
        return (
            row["status"] == "ok" and row["decision"] == "absent" and row["confidence"] >= threshold
        )

    def score(row):
        probabilities = row.get("probabilities") or {}
        value = probabilities.get("present")
        if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1:
            return value
        if row["decision"] == "present":
            return row["confidence"]
        if row["decision"] == "absent":
            return 1 - row["confidence"]
        return 0.5

    def expandable(region):
        return (
            region.depth < max_depth
            and max(region.width, region.height) > min_size
            and region.split()
        )

    def admit(lane, region, row):
        if row["status"] == "error":
            return
        if negative(row):
            pruned.append(region.id)
        elif expandable(region):
            heapq.heappush(lanes[lane], (-score(row), -region.depth, region.id, region, row))

    def observe(region):
        assert len(observations) < max_requests
        emit("region_started", attempt=len(observations) + 1, region=asdict(region))
        start = time.monotonic()
        try:
            row = {**evaluate(region), "region": asdict(region), "status": "ok"}
        except ProviderError as error:
            row = dict(
                region=asdict(region),
                status="error",
                error=str(error),
                generation_id=error.generation_id,
                usage=error.usage,
                finish_reason=error.finish_reason,
            )
        row["evaluation_seconds"] = round(time.monotonic() - start, 4)
        observations.append(row)
        if positive(row):
            positives[region.id] = row
        emit("region_finished", attempt=len(observations), observation=row)
        return row

    for lane, region in enumerate(coarse):
        if len(observations) >= max_requests:
            unchecked.extend(asdict(r) for r in coarse[lane:])
            break
        admit(lane, region, observe(region))

    # Visit every live coarse region before taking another refinement from one.
    # Within a region the highest presence score wins; alternatives stay queued.
    while len(observations) < max_requests and any(lanes):
        for lane, frontier in enumerate(lanes):
            if not frontier or len(observations) >= max_requests:
                continue
            _, _, _, parent, parent_row = heapq.heappop(frontier)
            children = parent.split()
            evaluated = []
            for index, child in enumerate(children):
                if len(observations) >= max_requests:
                    unchecked.extend(asdict(r) for r in children[index:])
                    break
                evaluated.append((child, observe(child)))
            complete = len(evaluated) == len(children)
            valid = complete and all(row["status"] == "ok" for _, row in evaluated)
            if positive(parent_row) and valid and not any(positive(row) for _, row in evaluated):
                backoffs.append(
                    dict(region=asdict(parent), reason="children_lost_positive_support")
                )
                emit("refinement_stopped", region=asdict(parent), reason=backoffs[-1]["reason"])
                continue
            for child, row in evaluated:
                admit(lane, child, row)

    unchecked.extend(asdict(item[3]) for lane in lanes for item in lane)
    candidates = [
        key for key in positives if not any(other.startswith(key + ".") for other in positives)
    ]
    return dict(
        requests=len(observations),
        errors=sum(row["status"] == "error" for row in observations),
        stop_reason="request_limit" if unchecked else "search_exhausted",
        wall_seconds=round(time.monotonic() - began, 4),
        observations=observations,
        candidates=candidates,
        backoffs=backoffs,
        pruned=pruned,
        untested=unchecked,
        config=dict(
            max_requests=max_requests,
            max_depth=max_depth,
            min_size=min_size,
            threshold=threshold,
            coarse_regions=len(coarse),
            policy="fair_priority_refinement",
        ),
    )
