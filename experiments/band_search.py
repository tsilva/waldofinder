"""Low-call, two-level row/column beam search with focused identity checks."""

from experiments.focused_verification import CONTEXT, focus_box, location_questions, verdict
from experiments.recenter_search import ask, window
from waldofinder.provider import ProviderError

VERSION = "waldo-row-column-beam-v2"


def map_questions(bands=5):
    """Change only the search-grid granularity; focused head questions stay fixed."""
    if type(bands) is not int or bands < 2:
        raise ValueError("At least two bands are required")
    result = location_questions()
    for axis, direction in (("x", "left to right"), ("y", "top to bottom")):
        if bands != 5:
            result[axis]["instructions"] = result[axis]["instructions"].replace(
                "five equal bands", f"{bands} equal bands"
            )
        result[axis]["criteria"] = {
            **{f"band{i}": f"Band {i + 1} of {bands} from {direction}." for i in range(bands)},
            "unknown": "No reliably located plausible head.",
        }
    return result


def map_location(provider, context, *, bands=5):
    return ask(
        provider,
        context,
        "bands",
        question_set=map_questions(bands),
        version=f"waldo-row-column-location-{bands}-v1",
        search_label=CONTEXT,
    )


def ranked_cells(box, answers, parent_score=1.0, *, bands=5):
    """Rank all intersections; products are heuristic, not joint probabilities."""
    probabilities = [answers[axis]["probabilities"] for axis in ("x", "y")]
    width, height = box[2] - box[0], box[3] - box[1]
    cells = []
    for y in range(bands):
        for x in range(bands):
            score = probabilities[0][f"band{x}"] * probabilities[1][f"band{y}"]
            local = window(
                ((x + 0.5) * width / bands, (y + 0.5) * height / bands),
                (width * 2 / bands, height * 2 / bands),
                (width, height),
            )
            cells.append(
                dict(
                    x=x,
                    y=y,
                    local_score=score,
                    score=parent_score * score,
                    box=tuple(local[i] + box[i % 2] for i in range(4)),
                )
            )
    return sorted(cells, key=lambda c: (-c["score"], c["y"], c["x"]))


def band_search(size, evaluate, *, max_requests=10, bands_per_axis=5):
    """One root map, two child maps, at most two three-call identity checks.

    evaluate(box, mode, head_box=None) must return the typed Decisions result.
    Annotations, previous detections and cached answers are never inputs.
    """
    if max_requests < 1:
        raise ValueError("A positive request cap is required")
    if type(bands_per_axis) is not int or bands_per_axis < 2:
        raise ValueError("At least two bands are required")
    rows, maps, candidates = [], [], []

    def invoke(box, mode, head_box=None):
        assert len(rows) < max_requests
        try:
            row = {**evaluate(tuple(box), mode, head_box=head_box), "status": "ok"}
            if mode in {"bands", "head_location"}:
                for axis in ("x", "y"):
                    if "probabilities" not in row.get("answers", {}).get(axis, {}):
                        row.update(status="error", error="Missing band probability distribution")
        except ProviderError as error:
            row = dict(
                status="error",
                error=str(error),
                usage=error.usage,
                generation_id=error.generation_id,
            )
        row.update(attempt=len(rows) + 1, box=tuple(box), mode=mode, head_box=head_box)
        rows.append(row)
        return row

    def finish(reason):
        return dict(
            version=VERSION,
            requests=len(rows),
            errors=sum(row["status"] == "error" for row in rows),
            stop_reason=reason,
            observations=rows,
            maps=maps,
            candidates=candidates,
            config=dict(
                max_requests=max_requests,
                bands_per_axis=bands_per_axis,
                beam_width=2,
                map_levels=2,
                crop_fraction=2 / bands_per_axis,
                max_candidates=2,
                head_stages=2,
                verification_view="native",
                scoring="product of unnormalized x/y marginals along the path",
            ),
        )

    root = (0, 0, *size)
    row = invoke(root, "bands")
    if row["status"] == "error":
        return finish("request_error")
    parents = ranked_cells(root, row["answers"], bands=bands_per_axis)
    maps.append(dict(attempt=row["attempt"], box=root, cells=parents))
    leaves = []
    for parent in parents[:2]:
        if len(rows) == max_requests:
            return finish("request_limit")
        row = invoke(parent["box"], "bands")
        if row["status"] == "error":
            return finish("request_error")
        children = ranked_cells(
            parent["box"], row["answers"], parent["score"], bands=bands_per_axis
        )
        maps.append(dict(attempt=row["attempt"], box=parent["box"], parent=parent, cells=children))
        leaves.extend(children)

    seen = set()
    for leaf in sorted(leaves, key=lambda c: (-c["score"], c["y"], c["x"])):
        context_box = leaf["box"]
        if context_box in seen:
            continue
        seen.add(context_box)
        if len(candidates) == 2:
            break
        if max_requests - len(rows) < 3:
            return finish("insufficient_verification_budget")
        candidate = dict(leaf=leaf, head_history=[], verdict="uncertain")
        candidates.append(candidate)
        active_box = context_box
        for _ in range(2):
            row = invoke(active_box, "head_location")
            if row["status"] == "error":
                return finish("request_error")
            local = focus_box(
                (active_box[2] - active_box[0], active_box[3] - active_box[1]), row["answers"]
            )
            if local is None:
                candidate["verdict"] = "unlocalized"
                break
            active_box = tuple(local[i] + active_box[i % 2] for i in range(4))
            candidate["head_history"].append(active_box)
        else:
            row = invoke(context_box, "head_context", head_box=active_box)
            candidate.update(verdict=verdict(row), verification_attempt=row["attempt"])
            if row["status"] == "error":
                return finish("request_error")
            if candidate["verdict"] == "accept":
                return finish("accepted_identity")
    return finish("candidate_limit")
