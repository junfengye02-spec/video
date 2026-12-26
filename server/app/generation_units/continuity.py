"""One relay decision for planning, previews, task snapshots and dispatch."""

from collections.abc import Mapping
from typing import Any


def independent_opening(shot: Mapping[str, Any]) -> bool:
    # Legacy 'cut' is a camera instruction, not a request to discard a tail.
    continuity = shot.get("continuity")
    return isinstance(continuity, Mapping) and continuity.get("boundary") in {
        "scene_first_shot",
        "cut_or_reverse",
    }


def opening_asset_id(shot: Mapping[str, Any]) -> str | None:
    """Accept raw and resolved frame references, excluding old carried tails."""
    continuity = shot.get("continuity") or {}
    frame = continuity.get("first_frame") or {}
    explicit = continuity.get("explicit_user_first_frame_asset_id")
    if explicit:
        return explicit
    if isinstance(frame, Mapping) and frame.get("source") != "inherited":
        return frame.get("asset_id")
    return None


def should_inherit_tail(unit: Any, first_shot: Mapping[str, Any]) -> bool:
    frozen = isinstance(unit, Mapping)
    previous = unit.get("predecessor_unit_id") if frozen else unit.predecessor_unit_id
    if not previous:
        return False
    segments = unit.get("prompt_segments") if frozen else unit.prompt_segments
    if segments:
        first = segments[0]
        index = (
            first.get("segment_index", 1)
            if isinstance(first, Mapping)
            else first.segment_index
        )
        if index > 1:
            # A single long action may have been split into several requests.
            # Only its opening segment gets the director's new composition.
            return True
    return not (independent_opening(first_shot) or opening_asset_id(first_shot))
