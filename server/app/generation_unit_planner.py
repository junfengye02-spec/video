from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any, Literal

from server.app.generation_units.continuity import (
    independent_opening,
    opening_asset_id,
    should_inherit_tail,
)
from server.app.video_catalog import (
    H3_PER_CALL_MODEL,
    H3_SHORT_REFERENCE_LIMIT,
    H3_VIDEO_MODEL,
    LUMEN_H3_STITCH,
    MUSE_VIDEO_MODEL,
)
from server.app.video_generation_adaptation import (
    GenerateAdaptation,
    VideoGenerationAdaptationRequest,
    stable_hash,
    validate_adaptation_result,
)
from server.app.video_model_profiles import (
    GenerationPlan,
    GenerationPlanIssue,
    GenerationSegment,
    GenerationUnit,
    VideoModelProfile,
    VideoOperation,
    maximum_duration_seconds,
    operation_for_shot,
    request_duration_seconds,
    video_model_profile,
)

ConfirmedStrategy = Literal["accept_model_duration", "accept_longer_duration"]
ProfileResolver = Callable[[str, VideoOperation, str], VideoModelProfile]
_PROTECTED_STATUSES = {"queued", "running", "waiting_provider", "complete"}
_BLOCKING_ISSUES = {
    "beat_cannot_split",
    "invalid_predecessor",
    "strict_duration_conflict",
    "operation_unverified",
    "generation_partition_impossible",
    "generation_boundary_conflict",
    "video_generation_adaptation_required",
    "video_model_contract_unknown",
}
_AUTO_SPLIT_THRESHOLD_SECONDS = 10.0


def build_generation_plan(
    *,
    storyboard: Mapping[str, Any],
    model_id: str,
    shot_ids: Sequence[str] | None = None,
    target_duration_seconds: float | None = None,
    provider: str = "newapi",
    operation: VideoOperation | None = None,
    model_profile: VideoModelProfile | None = None,
    profile_resolver: ProfileResolver | None = None,
    protected_units: Sequence[GenerationUnit | Mapping[str, Any]] = (),
    requested_regeneration_unit_ids: Sequence[str] = (),
    force_cut_after: Sequence[str] = (),
    force_merge_after: Sequence[str] = (),
    confirmed_strategy: ConfirmedStrategy | None = None,
    confirmed_beats: Sequence[Mapping[str, Any]] | None = None,
    series_bible: Mapping[str, Any] | None = None,
    adaptation_planner: GenerateAdaptation | None = None,
) -> GenerationPlan:
    ordered = _ordered_shots(storyboard)
    shots = _select_shots(ordered, shot_ids)
    requested_ids = [str(shot["id"]) for shot in shots]
    target = _positive_number(target_duration_seconds)
    policy = storyboard.get("duration_policy")
    director = policy in {"strict", "target", "director"}
    storyboard_revision = _storyboard_revision(storyboard)
    requested_regeneration_ids = sorted(
        {str(unit_id) for unit_id in requested_regeneration_unit_ids}
    )
    if model_profile is not None:
        _validate_profile_override(
            model_profile,
            provider=provider,
            model_id=model_id,
            operation=operation,
        )

    positions = {str(shot["id"]): index for index, shot in enumerate(shots)}
    shots_by_id = {str(shot["id"]): shot for shot in shots}
    issues: list[GenerationPlanIssue] = []
    protected = _normalize_protected_units(
        protected_units,
        requested_regeneration_ids=set(requested_regeneration_ids),
        shots=shots,
        positions=positions,
        shots_by_id=shots_by_id,
        profile_resolver=profile_resolver,
        storyboard_revision=storyboard_revision,
    )
    replacement_sources = _requested_replacement_sources(
        protected_units,
        requested_regeneration_ids=set(requested_regeneration_ids),
    )
    protected_segments_by_shot, fully_protected_shot_ids = _protected_segment_coverage(
        protected
    )
    pending = [
        shot for shot in shots if str(shot["id"]) not in fully_protected_shot_ids
    ]
    pending_ids = [str(shot["id"]) for shot in pending]
    original_positions = {str(shot["id"]): i for i, shot in enumerate(ordered)}
    cuts, merges = set(force_cut_after), set(force_merge_after)
    if cuts or merges:
        if len(cuts) != len(force_cut_after) or len(merges) != len(force_merge_after):
            raise ValueError("手动分界不能重复指定同一镜头。")
        boundary_issues = _validate_manual_boundaries(
            shots,
            original_positions,
            set(protected_segments_by_shot),
            cuts,
            merges,
        )
        issues.extend(boundary_issues)
        if boundary_issues:
            # A blocked preview must not spend money on long-shot adaptation.
            adaptation_planner = None
    active_merges = merges if not issues else set()

    protected_timeline_duration = sum(
        unit.timeline_duration_seconds or unit.requested_duration_seconds or 0
        for unit in protected
    )
    pending_target = (
        max(target - protected_timeline_duration, 0) if target is not None else None
    )
    if director and pending_target is not None:
        # Partially retained long shots are expanded as whole shots before we
        # remove their frozen segments. Restore those segments' original share
        # only for this step, so timing and adaptation IDs remain reproducible.
        retained_content = sum(
            segment.recommended_content_duration_seconds or 0
            for unit in protected
            for segment in unit.prompt_segments
            if segment.source_shot_id not in fully_protected_shot_ids
        )
        pending = _adjust_to_target(pending, pending_target + retained_content)
    pending_recommendation = sum(_recommended_duration(shot) or 0 for shot in pending)
    planned: list[GenerationUnit] = []
    planned_segments: list[GenerationSegment] = []
    next_sequence = 1
    relay_starts = set()
    seen_scenes = set()
    for shot in shots:
        key = (shot.get("episode_number"), shot.get("scene_id"))
        if not independent_opening(shot) and (
            key in seen_scenes or shot.get("predecessor_shot_id")
        ):
            relay_starts.add(str(shot["id"]))
        seen_scenes.add(key)
    runs = _pending_runs(pending, original_positions)
    # A frozen interval is a hard grouping boundary, not a separate time
    # budget. Carry one reachable duration across every unlocked interval.
    boundaries: dict[str, str] = {
        requested_ids[positions[shot_id] + 1]: "按手动分界在此切分"
        for shot_id in cuts
        if not issues
    }
    if policy == "strict" and len(runs) > 1:
        for left, right in pairwise(runs):
            before, after = left[-1], right[0]
            reason = "分集边界不能合拍"
            if before.get("episode_number") == after.get("episode_number"):
                reason = "保留中间已冻结或未选中的镜头，不能跨段合拍"
            boundaries[str(after["id"])] = reason
        runs = [pending]
    for run in runs:
        run_recommendation = sum(_recommended_duration(shot) or 0 for shot in run)
        run_target = None
        if pending_target is not None:
            if pending_recommendation > 0:
                run_target = (
                    pending_target * run_recommendation / pending_recommendation
                )
            elif pending:
                run_target = pending_target * len(run) / len(pending)
        run_units, run_segments, run_issues = _plan_run(
            run,
            provider=provider,
            model_id=model_id,
            operation=operation,
            model_profile=model_profile,
            profile_resolver=profile_resolver,
            target_hint=run_target,
            director=director,
            relay_starts=relay_starts,
            boundaries=boundaries,
            merge_after=active_merges,
            strict=policy == "strict",
            storyboard_revision=storyboard_revision,
            sequence_start=next_sequence,
            confirmed_beats=confirmed_beats,
            series_bible=series_bible,
            adaptation_planner=adaptation_planner,
            protected_segments_by_shot=protected_segments_by_shot,
        )
        planned.extend(run_units)
        planned_segments.extend(run_segments)
        next_sequence += len(run_segments)
        issues.extend(run_issues)
    planned_with_replacements: list[GenerationUnit] = []
    for unit in planned:
        replacement = next(
            (
                replacement_sources[key]
                for key in _replacement_source_keys(unit.model_dump(mode="json"))
                if key in replacement_sources
            ),
            None,
        )
        if replacement is None:
            planned_with_replacements.append(unit)
            continue
        replaced_id, replaced_revision = replacement
        planned_with_replacements.append(
            unit.model_copy(
                update={
                    "revision": (
                        replaced_revision + 1
                        if unit.id == replaced_id
                        else unit.revision
                    ),
                    "replaces_unit_id": replaced_id,
                }
            )
        )
    planned = planned_with_replacements

    units = sorted(
        [*protected, *planned],
        key=lambda unit: (
            positions[unit.source_shot_ids[0]],
            unit.prompt_segments[0].segment_index,
            min(segment.sequence for segment in unit.prompt_segments),
            unit.id,
        ),
    )
    issues.extend(_link_predecessors(units, shots_by_id, director=director))
    _validate_exact_coverage(
        [
            *(segment.id for unit in protected for segment in unit.prompt_segments),
            *(segment.id for segment in planned_segments),
        ],
        units,
    )
    generation_segments = sorted(
        (segment for unit in units for segment in unit.prompt_segments),
        key=lambda segment: (
            positions[segment.source_shot_id],
            segment.segment_index,
            segment.sequence,
            segment.id,
        ),
    )
    for unit in planned:
        issues.extend(_profile_issues(
            unit,
            director=director,
            inherits_tail=should_inherit_tail(unit, shots_by_id[unit.source_shot_ids[0]]),
        ))
        if active_merges.intersection(unit.source_shot_ids[:-1]):
            unit.group_reason = "按手动分界合拍。" + unit.group_reason

    durations = [unit.requested_duration_seconds for unit in units]
    complete_duration_plan = bool(durations) and all(
        duration is not None for duration in durations
    )
    native_total = (
        round(sum(duration for duration in durations if duration is not None), 3)
        if complete_duration_plan
        else None
    )
    timeline_total = (
        round(
            sum(
                unit.timeline_duration_seconds or unit.requested_duration_seconds or 0
                for unit in units
            ),
            6,
        )
        if complete_duration_plan
        else None
    )
    compatible = bool(
        complete_duration_plan
        and (
            target is None
            or math.isclose(
                timeline_total or 0,
                target,
                abs_tol=1e-6 if policy == "strict" else 0.05,
            )
        )
    )
    duration_difference = (
        round((timeline_total or 0) - target, 3)
        if native_total is not None and target is not None
        else None
    )
    mismatch = bool(target is not None and complete_duration_plan and not compatible)
    if mismatch:
        detail = ""
        if policy == "strict":
            if timeline_total > target:
                protected_lines = [
                    str(line["text"])
                    for shot in pending
                    for line in shot.get("dialogue") or []
                    if isinstance(line, Mapping)
                    and line.get("text")
                    and _dialogue_end(shot)
                ]
                detail = "已保留对白、受保护动作和采用区间的最低时长。"
                if protected_lines:
                    detail += "受保护台词含“" + protected_lines[0] + "”。"
            else:
                detail = "已达到当前可调范围或模型时长上限，无法继续延长。"
        issues.append(
            GenerationPlanIssue(
                code="strict_duration_conflict"
                if policy == "strict"
                else "target_duration_incompatible",
                message=(
                    (
                        f"当前镜组预计采用 {timeline_total:g} 秒，"
                        if director
                        else f"所选分镜按模型原生时长预计生成 {native_total:g} 秒，"
                    )
                    + f"与 {target:g} 秒的创意目标不一致。{detail}"
                ),
            )
        )

    accepted_mismatch = confirmed_strategy in {
        "accept_model_duration",
        "accept_longer_duration",
    }
    has_pending_generation = any(unit.status == "planned" for unit in planned)
    has_blocker = any(issue.code in _BLOCKING_ISSUES for issue in issues)
    # A fully retained project may legitimately be shorter than its original
    # creative target.  There is no provider call left to confirm in that
    # case, so a duration mismatch must not block reuse of the existing media.
    requires_confirmation = bool(
        mismatch
        and policy != "strict"
        and not ((cuts or merges) and has_blocker)
        and not accepted_mismatch
        and has_pending_generation
    )
    can_generate = bool(
        not has_blocker
        and complete_duration_plan
        and (not mismatch or accepted_mismatch or not has_pending_generation)
    )
    adaptation_options = _adaptation_options(
        issues=issues,
        mismatch=mismatch,
    )
    canonical = _plan_hash_payload(
        storyboard_revision=storyboard_revision,
        provider=provider,
        model_id=model_id,
        operation=operation,
        target=target,
        shots=shots,
        units=units,
        protected_ids=[unit.id for unit in protected],
        requested_regeneration_ids=requested_regeneration_ids,
        confirmed_strategy=confirmed_strategy,
    )
    if cuts or merges:
        canonical["force_cut_after"] = sorted(cuts)
        canonical["force_merge_after"] = sorted(merges)
    plan_id = _hash(canonical)
    covered_shot_ids = [
        shot_id
        for shot_id in requested_ids
        if any(shot_id in unit.source_shot_ids for unit in units)
    ]
    return GenerationPlan(
        id=plan_id,
        storyboard_revision=storyboard_revision,
        provider=provider,
        model_id=model_id,
        shot_ids=requested_ids,
        storyboard_shot_count=len(requested_ids),
        generation_unit_count=len(units),
        protected_generation_unit_ids=[unit.id for unit in protected],
        pending_shot_ids=pending_ids,
        covered_shot_ids=covered_shot_ids,
        covered_segment_ids=[segment.id for segment in generation_segments],
        target_duration_seconds=target,
        native_total_duration_seconds=native_total,
        timeline_total_duration_seconds=timeline_total,
        duration_difference_seconds=duration_difference,
        compatible_with_target=compatible,
        requires_confirmation=requires_confirmation,
        can_generate=can_generate,
        confirmed_strategy=confirmed_strategy,
        issues=issues,
        adaptation_options=adaptation_options,
        generation_segments=generation_segments,
        generation_units=units,
    )


def _ordered_shots(storyboard: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw_shots = storyboard.get("shots", [])
    if not isinstance(raw_shots, list):
        raise ValueError("storyboard shots must be an array")  # noqa: TRY004 - API maps malformed plans to 422
    ordered = sorted(
        (shot for shot in raw_shots if isinstance(shot, Mapping) and shot.get("id")),
        key=lambda shot: (
            _safe_int(shot.get("episode_number"), 0),
            _safe_int(shot.get("index"), 0),
            str(shot.get("id")),
        ),
    )
    ids = [str(shot["id"]) for shot in ordered]
    if len(ids) != len(set(ids)):
        raise ValueError("storyboard shot IDs must be unique")
    return ordered


def _select_shots(
    ordered: Sequence[Mapping[str, Any]], shot_ids: Sequence[str] | None
) -> list[Mapping[str, Any]]:
    if shot_ids is None:
        selected = list(ordered)
    else:
        requested = [str(shot_id) for shot_id in shot_ids]
        if len(requested) != len(set(requested)):
            raise ValueError("generation plan shot IDs must be unique")
        requested_set = set(requested)
        selected = [shot for shot in ordered if str(shot["id"]) in requested_set]
        if len(selected) != len(requested_set):
            raise ValueError("generation plan contains unavailable shots")
    if not selected:
        raise ValueError("generation plan requires at least one shot")
    return selected


def _validate_manual_boundaries(
    shots: Sequence[Mapping[str, Any]],
    original_positions: Mapping[str, int],
    protected: set[str],
    cuts: set[str],
    merges: set[str],
) -> list[GenerationPlanIssue]:
    adjacent = {
        str(left["id"]): (left, right)
        for left, right in pairwise(shots)
        if original_positions[str(right["id"])]
        == original_positions[str(left["id"])] + 1
    }
    if (cuts | merges) - adjacent.keys():
        raise ValueError("手动分界必须指定选中范围内的镜头，且同时选中紧随其后的镜头。")
    issues = []
    for shot_id in sorted(cuts | merges, key=original_positions.__getitem__):
        left, right = adjacent[shot_id]
        if shot_id in cuts and shot_id in merges:
            reason = "不能同时切分和合拍"
        elif shot_id in protected or str(right["id"]) in protected:
            reason = "涉及已冻结单元，不能移动分界"
        elif left.get("locked") or right.get("locked"):
            reason = "涉及锁定镜头，不能移动分界"
        elif shot_id in cuts and left.get("can_end_unit") is False:
            reason = "此处为禁切点，必须保留完整动作或台词"
        elif shot_id in merges and left.get("episode_number") != right.get(
            "episode_number"
        ):
            reason = "不能跨集合拍"
        elif shot_id in merges and left.get("scene_id") != right.get("scene_id"):
            reason = "不能跨场次合拍"
        elif shot_id in merges and (
            right.get("predecessor_shot_id")
            or _continuity_value(right, "first_frame")
            or _continuity_value(left, "last_frame")
        ):
            reason = "相邻镜头有独立的首尾帧或指定前序，不能合拍"
        else:
            continue
        issues.append(
            GenerationPlanIssue(
                code="generation_boundary_conflict",
                shot_id=shot_id,
                message=f"镜头 {shot_id} 后{reason}。",
            )
        )
    return issues


def _validate_profile_override(
    profile: VideoModelProfile,
    *,
    provider: str,
    model_id: str,
    operation: VideoOperation | None,
) -> None:
    if profile.provider != provider or profile.model_id != model_id:
        raise ValueError("model profile does not match provider and model")
    if operation is not None and profile.operation != operation:
        raise ValueError("model profile does not match the requested operation")


def _normalize_protected_units(
    values: Sequence[GenerationUnit | Mapping[str, Any]],
    *,
    requested_regeneration_ids: set[str],
    shots: Sequence[Mapping[str, Any]],
    positions: Mapping[str, int],
    shots_by_id: Mapping[str, Mapping[str, Any]],
    profile_resolver: ProfileResolver | None,
    storyboard_revision: str,
) -> list[GenerationUnit]:
    result: list[GenerationUnit] = []
    covered_segments: set[str] = set()
    for value in values:
        raw = (
            value.model_dump(mode="json")
            if isinstance(value, GenerationUnit)
            else dict(value)
        )
        unit_id = str(raw.get("id") or "")
        if not unit_id:
            raise ValueError("protected unit ID is required")
        if unit_id in requested_regeneration_ids:
            continue
        status = str(raw.get("status") or "complete")
        if status not in _PROTECTED_STATUSES:
            continue
        source_ids = [
            str(shot_id)
            for shot_id in (raw.get("source_shot_ids") or raw.get("shot_ids") or [])
        ]
        _validate_protected_mapping(
            unit_id,
            source_ids,
            raw.get("source_shot_versions"),
            positions=positions,
            shots_by_id=shots_by_id,
        )
        source_shots = [shots_by_id[shot_id] for shot_id in source_ids]
        unit_operation = _operation_value(raw.get("operation"))
        unit_provider = str(raw.get("provider") or "newapi")
        unit_model = str(raw.get("model_id") or "legacy_unknown")
        profile_value = raw.get("profile")
        profile = (
            VideoModelProfile.model_validate(profile_value)
            if isinstance(profile_value, Mapping)
            else _resolve_profile(
                profile_resolver,
                model_id=unit_model,
                operation=unit_operation,
                provider=unit_provider,
            )
        )
        prompt_segments = _normalize_generation_segments(
            raw.get("prompt_segments"),
            source_shots=source_shots,
            source_segment_ids=raw.get("source_segment_ids"),
            storyboard_revision=storyboard_revision,
            profile_revision=profile.profile_revision,
            sequence_start=positions[source_ids[0]] + 1,
            legacy_unit_id=unit_id,
        )
        source_segment_ids = [segment.id for segment in prompt_segments]
        overlap = covered_segments.intersection(source_segment_ids)
        if overlap:
            raise ValueError(
                "protected units overlap on segments: " + ", ".join(sorted(overlap))
            )
        covered_segments.update(source_segment_ids)
        result.append(
            GenerationUnit(
                id=unit_id,
                revision=max(_safe_int(raw.get("revision"), 1), 1),
                status=status,
                shot_ids=source_ids,
                source_shot_ids=source_ids,
                source_beat_ids=_source_beat_ids(
                    source_shots, raw.get("source_beat_ids")
                ),
                source_segment_ids=source_segment_ids,
                prompt_segments=prompt_segments,
                group_reason=str(raw.get("group_reason") or "保留已冻结的单元范围。"),
                provider=unit_provider,
                model_id=unit_model,
                operation=unit_operation,
                requested_duration_seconds=_positive_number(
                    raw.get("requested_duration_seconds")
                ),
                source_duration_seconds=_positive_number(
                    raw.get("source_duration_seconds")
                ),
                timeline_duration_seconds=_positive_number(
                    raw.get("timeline_duration_seconds")
                ),
                output_asset_id=_optional_string(raw.get("output_asset_id")),
                output_path=_optional_string(raw.get("output_path")),
                billing_job_id=_optional_string(raw.get("billing_job_id")),
                task_item_id=_optional_string(raw.get("task_item_id")),
                replaces_unit_id=_optional_string(raw.get("replaces_unit_id")),
                profile=profile,
            )
        )
    return sorted(
        result,
        key=lambda unit: (
            positions[unit.source_shot_ids[0]],
            unit.prompt_segments[0].segment_index,
            min(segment.sequence for segment in unit.prompt_segments),
            unit.id,
        ),
    )


def _validate_protected_mapping(
    unit_id: str,
    source_ids: Sequence[str],
    versions: Any,
    *,
    positions: Mapping[str, int],
    shots_by_id: Mapping[str, Mapping[str, Any]],
) -> None:
    if not source_ids or any(shot_id not in positions for shot_id in source_ids):
        raise ValueError(f"protected unit {unit_id} contains unavailable shots")
    indexes = [positions[shot_id] for shot_id in source_ids]
    if indexes != list(range(indexes[0], indexes[0] + len(indexes))):
        raise ValueError(f"protected unit {unit_id} must cover consecutive shots")
    episodes = {shots_by_id[shot_id].get("episode_number") for shot_id in source_ids}
    if len(episodes) != 1:
        raise ValueError(f"protected unit {unit_id} cannot cross episode boundaries")
    if isinstance(versions, Mapping):
        version_map = {str(key): _safe_int(value, 0) for key, value in versions.items()}
    elif isinstance(versions, list) and len(versions) == len(source_ids):
        version_map = {
            shot_id: _safe_int(version, 0)
            for shot_id, version in zip(source_ids, versions, strict=True)
        }
    else:
        version_map = {}
    for shot_id, expected in version_map.items():
        current = _safe_int(shots_by_id[shot_id].get("version"), 1)
        if expected != current:
            raise ValueError(
                f"protected unit {unit_id} references a stale shot version"
            )


def _protected_segment_coverage(
    units: Sequence[GenerationUnit],
) -> tuple[dict[str, set[str]], set[str]]:
    segment_ids_by_shot: dict[str, set[str]] = {}
    indexes_by_shot: dict[str, set[int]] = {}
    counts_by_shot: dict[str, set[int]] = {}
    for unit in units:
        for segment in unit.prompt_segments:
            shot_id = segment.source_shot_id
            segment_ids_by_shot.setdefault(shot_id, set()).add(segment.id)
            indexes_by_shot.setdefault(shot_id, set()).add(segment.segment_index)
            counts_by_shot.setdefault(shot_id, set()).add(segment.segment_count)

    fully_covered = {
        shot_id
        for shot_id, indexes in indexes_by_shot.items()
        if len(counts_by_shot[shot_id]) == 1
        and indexes == set(range(1, next(iter(counts_by_shot[shot_id])) + 1))
    }
    return segment_ids_by_shot, fully_covered


def _requested_replacement_sources(
    values: Sequence[GenerationUnit | Mapping[str, Any]],
    *,
    requested_regeneration_ids: set[str],
) -> dict[tuple[str, ...], tuple[str, int]]:
    candidates: dict[tuple[str, ...], set[tuple[str, int]]] = {}
    for value in values:
        raw = (
            value.model_dump(mode="json")
            if isinstance(value, GenerationUnit)
            else value
        )
        unit_id = str(raw.get("id") or "")
        if unit_id not in requested_regeneration_ids:
            continue
        source = (unit_id, max(_safe_int(raw.get("revision"), 1), 1))
        for key in _replacement_source_keys(raw):
            candidates.setdefault(key, set()).add(source)
    return {
        key: next(iter(sources))
        for key, sources in candidates.items()
        if len(sources) == 1
    }


def _replacement_source_keys(raw: Mapping[str, Any]) -> list[tuple[str, ...]]:
    keys: list[tuple[str, ...]] = []
    segment_ids = tuple(
        str(segment_id) for segment_id in (raw.get("source_segment_ids") or [])
    )
    if segment_ids:
        keys.append(("segments", *segment_ids))

    coverage: list[str] = []
    prompt_segments = raw.get("prompt_segments")
    if isinstance(prompt_segments, list):
        for segment in prompt_segments:
            if not isinstance(segment, Mapping):
                coverage = []
                break
            shot_id = str(segment.get("source_shot_id") or segment.get("shot_id") or "")
            segment_index = _safe_int(segment.get("segment_index"), 0)
            segment_count = _safe_int(segment.get("segment_count"), 0)
            if not shot_id or segment_index <= 0 or segment_count <= 0:
                coverage = []
                break
            coverage.append(f"{shot_id}:{segment_index}/{segment_count}")
    if coverage:
        keys.append(("coverage", *coverage))

    shot_ids = tuple(
        str(shot_id)
        for shot_id in (raw.get("source_shot_ids") or raw.get("shot_ids") or [])
    )
    if shot_ids:
        keys.append(("shots", *shot_ids))
    return keys


def _link_predecessors(
    units: Sequence[GenerationUnit],
    shots_by_id: Mapping[str, Mapping[str, Any]],
    *,
    director: bool,
) -> list[GenerationPlanIssue]:
    """Resolve dependencies independently of playback and internal camera cuts."""
    issues: list[GenerationPlanIssue] = []
    by_scene: dict[tuple[int | None, str | None], str] = {}
    by_shot: dict[tuple[int | None, str], str] = {}
    previous_states: dict[str, str] = {}
    for index, unit in enumerate(units):
        shot = shots_by_id[unit.source_shot_ids[0]]
        episode = shot.get("episode_number")
        unit.scene_id = _optional_string(shot.get("scene_id"))
        key = (episode, unit.scene_id)
        predecessor = by_scene.get(key)
        explicit = shot.get("predecessor_shot_id")
        if unit.prompt_segments[0].segment_index == 1:
            if explicit:
                predecessor = by_shot.get((episode, str(explicit)))
                if not predecessor:
                    issues.append(
                        GenerationPlanIssue(
                            code="invalid_predecessor",
                            shot_id=str(shot["id"]),
                            message="指定前序缺失、跨集或不在本镜之前。",
                        )
                    )
            elif (
                not director
                and index
                and _continuity_value(shot, "mode") == "carry"
                and _continuity_value(shot, "inherit_previous_tail")
                and not predecessor
            ):
                previous = units[index - 1]
                if shots_by_id[previous.shot_ids[0]].get("episode_number") == episode:
                    predecessor = previous.id
        unit.predecessor_unit_id = predecessor
        if predecessor and unit.status == "planned":
            if should_inherit_tail(unit, shot):
                reason = "承接前序采用尾帧。"
            else:
                reason = "等前序完成，独立构图，不引用前序尾帧。"
            unit.group_reason = reason + unit.group_reason
            first = unit.prompt_segments[0]
            if (
                predecessor in previous_states
                and first.start_state.startswith("Established state before ")
                and _continuity_value(shot, "boundary") != "scene_first_shot"
            ):
                unit.prompt_segments[0] = first.model_copy(
                    update={"start_state": previous_states[predecessor]}
                )
        end_state = unit.prompt_segments[-1].end_state
        if end_state and not end_state.startswith("Established state after "):
            previous_states[unit.id] = end_state
        by_scene[key] = unit.id
        for shot_id in unit.source_shot_ids:
            by_shot[episode, shot_id] = unit.id

    return issues


def _pending_runs(
    pending: Sequence[Mapping[str, Any]], positions: Mapping[str, int]
) -> list[list[Mapping[str, Any]]]:
    runs: list[list[Mapping[str, Any]]] = []
    for shot in pending:
        if not runs:
            runs.append([shot])
            continue
        previous = runs[-1][-1]
        adjacent = positions[str(shot["id"])] == positions[str(previous["id"])] + 1
        same_episode = shot.get("episode_number") == previous.get("episode_number")
        if adjacent and same_episode:
            runs[-1].append(shot)
        else:
            runs.append([shot])
    return runs


@dataclass
class _PlanningAssets:
    looks: dict[str, list[tuple[str, str]]]
    refs: dict[str, set[str]]
    optional: set[str]


def _planning_assets(
    shots: Sequence[Mapping[str, Any]],
    series_bible: Mapping[str, Any] | None,
) -> _PlanningAssets:
    """Resolve forward and reverse links exactly once for all candidate groups."""
    refs = {
        str(shot["id"]): {str(ref).strip() for ref in shot.get("asset_ids") or []}
        for shot in shots
    }
    looks: dict[str, list[tuple[str, str]]] = {}
    by_asset: dict[str, tuple[str, str]] = {}
    optional: set[str] = set()
    for asset in (series_bible or {}).get("assets") or []:
        if not isinstance(asset, Mapping) or not asset.get("id"):
            continue
        aid = str(asset["id"]).strip()
        if asset.get("kind") in {"scene", "prop"} and not asset.get("required"):
            optional.add(aid)
            # Older boards keep reverse links for text-only set and prop
            # descriptions. With no image they use no attachment slot.
            # Explicit shot selections, identities and required assets still
            # reserve their slots even before the corresponding image exists.
            if not asset.get("reference_images"):
                continue
        for sid in asset.get("shot_ids") or []:
            if str(sid).strip() in refs:
                refs[str(sid).strip()].add(aid)
        if asset.get("kind") == "character" and asset.get("character_id"):
            by_asset[aid] = (
                str(asset["character_id"]).strip(),
                str(asset.get("look_id") or "").strip(),
            )
    for sid, aids in refs.items():
        looks[sid] = [by_asset[aid] for aid in sorted(aids) if aid in by_asset]
    return _PlanningAssets(looks, refs, optional)


def _plan_run(
    shots: Sequence[Mapping[str, Any]],
    *,
    provider: str,
    model_id: str,
    operation: VideoOperation | None,
    model_profile: VideoModelProfile | None,
    profile_resolver: ProfileResolver | None,
    target_hint: float | None,
    director: bool,
    relay_starts: set[str],
    boundaries: Mapping[str, str],
    merge_after: set[str],
    strict: bool,
    storyboard_revision: str,
    sequence_start: int,
    confirmed_beats: Sequence[Mapping[str, Any]] | None,
    series_bible: Mapping[str, Any] | None,
    adaptation_planner: GenerateAdaptation | None,
    protected_segments_by_shot: Mapping[str, set[str]],
) -> tuple[list[GenerationUnit], list[GenerationSegment], list[GenerationPlanIssue]]:
    issues: list[GenerationPlanIssue] = []

    def start_operation(shot: Mapping[str, Any]) -> VideoOperation:
        if not director or operation:
            return _shot_operation(shot, operation)
        if model_profile is not None:
            return model_profile.operation
        continuity = shot.get("continuity") or {}
        # A transition within a request does not need its own first-frame input.
        native = operation_for_shot(
            {**shot, "continuity": {**continuity, "inherit_previous_tail": False}}
        )
        if native == "text_to_video" and str(shot["id"]) in relay_starts:
            return "image_to_video"
        return native

    operations = [start_operation(shot) for shot in shots]
    profiles_by_operation = {
        op: _profile_for_operation(
            model_profile,
            provider=provider,
            model_id=model_id,
            operation=op,
            profile_resolver=profile_resolver,
        )
        for op in dict.fromkeys(operations)
    }
    profiles = [profiles_by_operation[op] for op in operations]
    relay_profile = None
    if director and not operation and not model_profile:
        relay_profile = profiles_by_operation.get("image_to_video") or _resolve_profile(
            profile_resolver,
            model_id=model_id,
            operation="image_to_video",
            provider=provider,
        )
    segments: list[GenerationSegment] = []
    segment_shots: list[Mapping[str, Any]] = []
    segment_operations: list[VideoOperation] = []
    segment_profiles: list[VideoModelProfile] = []
    next_sequence = sequence_start
    for index, shot in enumerate(shots):
        created, segment_issues = _segments_for_shot(
            shot,
            all_shots=shots,
            profile=profiles[index],
            relay_profile=relay_profile,
            director=director,
            storyboard_revision=storyboard_revision,
            sequence_start=next_sequence,
            confirmed_beats=confirmed_beats,
            series_bible=series_bible,
            adaptation_planner=adaptation_planner,
        )
        issues.extend(segment_issues)
        segments.extend(created)
        segment_shots.extend([shot] * len(created))
        for segment in created:
            active = (
                relay_profile
                if relay_profile and segment.segment_index > 1
                else profiles[index]
            )
            segment_operations.append(active.operation)
            segment_profiles.append(active)
        next_sequence += len(created)
    protected_segment_ids = set().union(
        *(protected_segments_by_shot.get(str(shot["id"]), set()) for shot in shots)
    )
    generated_segment_ids = {segment.id for segment in segments}
    missing_protected = protected_segment_ids - generated_segment_ids
    if missing_protected:
        raise ValueError(
            "protected generation segments no longer match the current segment plan"
        )
    if protected_segment_ids:
        keep = [
            index
            for index, segment in enumerate(segments)
            if segment.id not in protected_segment_ids
        ]
        segments = [segments[index] for index in keep]
        segment_shots = [segment_shots[index] for index in keep]
        segment_operations = [segment_operations[index] for index in keep]
        segment_profiles = [segment_profiles[index] for index in keep]
    if not segments:
        return [], [], issues
    desired_by_shot = dict(
        zip(
            (str(shot["id"]) for shot in shots),
            _desired_durations(shots, target_hint),
            strict=True,
        )
    )
    # A missing recommendation must not count as a zero-second beat during packing.
    for index, segment in enumerate(segments):
        if segment.recommended_content_duration_seconds is None:
            shot = segment_shots[index]
            desired = desired_by_shot[segment.source_shot_id]
            minimum = _duration_minimum(shot)
            profile = segment_profiles[index]
            cap = maximum_duration_seconds(profile)
            if cap:
                seconds = max(
                    minimum,
                    min(
                        cap,
                        desired
                        or minimum
                        or request_duration_seconds(profile, None)
                        or cap,
                    ),
                )
                segments[index] = segment.model_copy(
                    update={"recommended_content_duration_seconds": round(seconds, 6)}
                )
    assets = _planning_assets(shots, series_bible)
    groups, conflict = _partition(
        segments,
        shots=segment_shots,
        assets=assets,
        operations=segment_operations,
        profiles=segment_profiles,
        target=target_hint,
        director=director,
        strict=strict,
        boundaries=boundaries,
        merge_after=merge_after,
    )
    if groups is None:
        issues.append(
            GenerationPlanIssue(
                code="generation_partition_impossible",
                message=conflict,
            )
        )
        groups = _singleton_partition(segments)
    elif strict and target_hint:
        _redistribute_strict(
            groups, segments, segment_shots, segment_profiles, target_hint
        )

    units: list[GenerationUnit] = []
    for start, end in groups:
        group_segments = list(segments[start:end])
        group_shots = list(segment_shots[start:end])
        group_operation = segment_operations[start]
        profile = segment_profiles[start]
        recommended = sum(
            seg.recommended_content_duration_seconds or 0 for seg in group_segments
        )
        duration = request_duration_seconds(profile, recommended)
        if duration:
            group_segments = _fit_clip(group_segments, group_shots, duration)
            segments[start:end] = group_segments
        units.append(
            _new_unit(
                group_segments,
                group_shots,
                provider=provider,
                model_id=model_id,
                operation=group_operation,
                profile=profile,
                requested_duration_seconds=duration,
            )
        )
        if director or profile.duration_mode != "fixed":
            units[-1].timeline_duration_seconds = (
                round(
                    sum(
                        seg.recommended_content_duration_seconds or 0
                        for seg in group_segments
                    ),
                    6,
                )
                or None
            )
        boundary = "当前连续段结束"
        if end < len(segments):
            rejection = _group_rejection(
                segments,
                shots=segment_shots,
                start=start,
                end=end + 1,
                assets=assets,
                operations=segment_operations,
                profiles=segment_profiles,
                director=director,
                boundaries=boundaries,
                merge_after=merge_after,
            )
            next_seconds = segments[end].recommended_content_duration_seconds or 0
            cap = maximum_duration_seconds(profile)
            if rejection:
                boundary = rejection
            elif (
                segment_shots[end - 1].get("round_id")
                and segment_shots[end].get("round_id")
                and segment_shots[end - 1]["round_id"] != segment_shots[end]["round_id"]
            ):
                boundary = "在导演指定的戏剧回合之间切分"
            elif _shot_transition(segment_shots[end]) == "continuous":
                boundary = "下一镜沿用当前构图，在此接力可避免起帧切换机位"
            elif cap and recommended + next_seconds > cap + 1e-8:
                boundary = (
                    f"再并一镜需 {recommended + next_seconds:g} 秒，超过 {cap:g} 秒上限"
                )
            else:
                boundary = "此处分组可为后段保留完整动作，减少整段请求余量"
        if any(shot.get("can_end_unit") is False for shot in group_shots[:-1]):
            boundary = "禁切镜头合拍，" + boundary
        units[-1].group_reason = conflict or _group_reason(units[-1], boundary)
    return units, segments, issues


def _group_reason(unit: GenerationUnit, boundary: str) -> str:
    profile = unit.profile
    duration = unit.requested_duration_seconds
    if duration is None:
        return "当前模式尚未配置合法请求时长。"
    if profile.duration_mode == "fixed":
        mode = "固定档"
    elif profile.duration_mode == "supported_values":
        mode = "离散档"
    elif profile.step_duration_seconds:
        mode = f"按 {profile.step_duration_seconds:g} 秒步长"
    else:
        mode = "按内容时长"
    adopted = unit.timeline_duration_seconds or duration
    padding = duration - adopted
    timing = f"{mode}请求 {duration:g} 秒"
    if padding > 1e-6:
        timing += f"，计划采用 {adopted:g} 秒，尾部 {padding:g} 秒可裁"
    return f"{boundary}。{timing}。"


@dataclass(frozen=True, slots=True)
class _PartitionState:
    compression: float = 0
    seconds: float = 0
    round_breaks: int = 0
    camera_cuts: int = 0
    pacing: float = 0
    endpoints: tuple[int, ...] = ()


def _pacing_penalty(shots: Sequence[Mapping[str, Any]], seconds: float) -> float:
    """Break ties only. Never pad a shot or buy another call for these ranges."""
    if not any(shot.get("round_id") for shot in shots):
        return 0
    lines = {
        line.get("line_id") or (shot["id"], index)
        for shot in shots
        for index, line in enumerate(shot.get("dialogue") or [])
        if isinstance(line, Mapping)
    }
    low, high, beats = (10, 15, 4) if lines else (8, 12, 3)
    return (
        max(0, low - seconds, seconds - high)
        + max(0, 2 - len(shots), len(shots) - beats)
        + max(0, len(lines) - 3)
    )


def _partition(
    segments: Sequence[GenerationSegment],
    *,
    shots: Sequence[Mapping[str, Any]],
    assets: _PlanningAssets,
    operations: Sequence[VideoOperation],
    profiles: Sequence[VideoModelProfile],
    target: float | None,
    director: bool,
    strict: bool,
    boundaries: Mapping[str, str],
    merge_after: set[str],
) -> tuple[tuple[tuple[int, int], ...] | None, str]:
    # Compare complete prefixes. Keep call-count alternatives for legacy fixed
    # targets, which include all padding in their requested runtime.
    count = len(segments)
    legacy_fixed = not director and all(p.duration_mode == "fixed" for p in profiles)
    desired = [seg.recommended_content_duration_seconds or 0 for seg in segments]
    floors = [
        min(seconds, _duration_minimum(shot) or seconds)
        if (target or not legacy_fixed) and segment.segment_count == 1
        else seconds
        for shot, segment, seconds in zip(shots, segments, desired, strict=True)
    ]
    fixed = profiles[0].fixed_duration_seconds
    budget = math.ceil(target / fixed) if target and fixed else 0

    def score(n: int, state: _PartitionState) -> tuple:
        if legacy_fixed:
            return max(0, n - budget), state.compression, n, state.camera_cuts, state.endpoints
        # First minimize requested seconds and calls. Preserve dramatic rounds
        # ahead of camera cuts and use pacing only for equivalent partitions.
        return (
            round(state.seconds + state.compression, 6),
            n,
            state.round_breaks,
            state.camera_cuts,
            state.compression,
            state.pacing,
            state.endpoints,
        )

    # All partitions of a prefix have the same sum of lower bounds. Group
    # caps can change its upper bound. Preserve different reachable lengths
    # until the target is met, then retain only the best equivalent prefix.
    ceiling = _natural_ceilings(segments, shots)
    goal = target if strict and target else 0.0
    states: list[dict[tuple[int, float], _PartitionState]] = [{} for _ in range(count + 1)]
    states[0][0, 0.0] = _PartitionState()
    conflict = "当前模式无法覆盖完整镜组。"
    for start in range(count):
        if not states[start]:
            continue
        if goal:
            # For equal call counts a cheaper prefix that can accommodate at
            # least as much content dominates a more constrained alternative.
            best_scores: dict[int, tuple] = {}
            for key in sorted(states[start], reverse=True):
                calls, _ = key
                value = score(calls, states[start][key])
                if calls in best_scores and best_scores[calls] <= value:
                    del states[start][key]
                else:
                    best_scores[calls] = value
        profile = profiles[start]
        cap = maximum_duration_seconds(profile)
        for end in range(start + 1, count + 1):
            minimum = sum(floors[start:end])
            rejection = _group_rejection(
                segments,
                shots=shots,
                start=start,
                end=end,
                assets=assets,
                operations=operations,
                profiles=profiles,
                director=director,
                boundaries=boundaries,
                merge_after=merge_after,
            )
            if not rejection and cap and minimum > cap + 1e-8:
                rejection = f"至少需要 {minimum:g} 秒，超过当前模式 {cap:g} 秒上限"
            if rejection:
                ids = "、".join(seg.source_shot_id for seg in segments[start:end])
                locked = (
                    "禁切镜组"
                    if any(
                        shot.get("can_end_unit") is False
                        for shot in shots[start : end - 1]
                    )
                    else "镜组"
                )
                if any(
                    seg.source_shot_id in merge_after
                    for seg in segments[start : end - 1]
                ):
                    locked = "手动镜组"
                conflict = f"{locked} {ids} 无法合拍，{rejection}。"
                # A short H3 call can only bind seven images. A longer legal
                # grouping may enter its 20/30s mode with nine available slots.
                if profile.model_id == H3_PER_CALL_MODEL and (cap or 0) > 15 and (
                    sum(desired[start:end]) <= 15
                ):
                    continue
                break
            if (
                end < count
                and segments[end - 1].source_shot_id in merge_after
                and segments[end].source_shot_id != segments[end - 1].source_shot_id
            ):
                continue
            if end < count and not _segment_boundary_allows_split(
                shots[end - 1], shots[end], segments[end - 1], segments[end]
            ):
                continue
            need = sum(desired[start:end])
            upper = min(sum(ceiling[start:end]), cap or math.inf)
            request = request_duration_seconds(profile, need) or need
            compression = max(0, need - request)
            cut = int(
                end < count
                and shots[end].get("scene_id") == shots[end - 1].get("scene_id")
                and _shot_transition(shots[end]) != "continuous"
            )
            round_break = bool(
                director and end < count and shots[end - 1].get("round_id")
                and shots[end - 1].get("round_id") == shots[end].get("round_id")
                and shots[end - 1].get("scene_id") == shots[end].get("scene_id")
            )
            pacing = (
                _pacing_penalty(shots[start:end], min(need, request)) if director else 0
            )
            for (calls, available), prefix in states[start].items():
                candidate = _PartitionState(
                    compression=round(prefix.compression + compression, 6),
                    seconds=round(prefix.seconds + request, 6),
                    round_breaks=prefix.round_breaks + round_break,
                    camera_cuts=prefix.camera_cuts + cut,
                    pacing=round(prefix.pacing + pacing, 6),
                    endpoints=(*prefix.endpoints, -end),
                )
                key = calls + 1, min(goal, round(available + upper, 6))
                old = states[end].get(key)
                if old is None or score(calls + 1, candidate) < score(calls + 1, old):
                    states[end][key] = candidate
    if not states[count]:
        return None, conflict
    best = min(
        states[count],
        key=lambda key: (goal - key[1], score(key[0], states[count][key])),
    )
    ends = [-offset for offset in states[count][best].endpoints]
    return tuple(zip([0, *ends[:-1]], ends, strict=True)), ""


def _natural_ceilings(
    segments: Sequence[GenerationSegment], shots: Sequence[Mapping[str, Any]]
) -> list[float]:
    ceilings = []
    for segment, shot in zip(segments, shots, strict=True):
        seconds = segment.recommended_content_duration_seconds or 0
        if segment.segment_count == 1:
            seconds = max(seconds, _duration_maximum(shot) or 0)
        ceilings.append(seconds)
    return ceilings


def _redistribute_strict(
    groups: Sequence[tuple[int, int]],
    segments: list[GenerationSegment],
    shots: Sequence[Mapping[str, Any]],
    profiles: Sequence[VideoModelProfile],
    target: float,
) -> None:
    """Move time lost to a binding call cap only into natural slack elsewhere."""
    ceiling = _natural_ceilings(segments, shots)
    capacity = []
    for start, end in groups:
        cap = maximum_duration_seconds(profiles[start]) or math.inf
        segments[start:end] = _fit_clip(segments[start:end], shots[start:end], cap)
        used = sum(
            seg.recommended_content_duration_seconds or 0 for seg in segments[start:end]
        )
        capacity.append(max(0, min(cap, sum(ceiling[start:end])) - used))
    remaining = round(
        target - sum(seg.recommended_content_duration_seconds or 0 for seg in segments),
        6,
    )
    if remaining <= 0:
        return
    for (start, end), room in zip(groups, capacity, strict=True):
        allocation = min(remaining, room)
        for i in range(start, end):
            seconds = segments[i].recommended_content_duration_seconds or 0
            change = min(allocation, ceiling[i] - seconds)
            if change > 0:
                segments[i] = segments[i].model_copy(
                    update={
                        "recommended_content_duration_seconds": round(
                            seconds + change, 6
                        )
                    }
                )
                remaining -= change
                allocation -= change


def _fit_clip(
    segments: list[GenerationSegment],
    shots: Sequence[Mapping[str, Any]],
    seconds: float,
) -> list[GenerationSegment]:
    durations = [
        segment.recommended_content_duration_seconds or 0 for segment in segments
    ]
    over = sum(durations) - seconds
    if over <= 1e-8:
        return segments
    slack = [
        max(0.0, duration - (_duration_minimum(shot) or duration))
        for shot, duration in zip(shots, durations, strict=True)
    ]
    total = sum(slack)
    if not total:
        return segments
    result = []
    fraction = min(1.0, over / total)
    available = previous = 0.0
    for segment, duration, room in zip(segments, durations, slack, strict=True):
        available += room
        change = round(available * fraction, 6)
        result.append(
            segment.model_copy(
                update={
                    "recommended_content_duration_seconds": round(
                        duration - change + previous, 6
                    )
                }
            )
        )
        previous = change
    return result


def _group_rejection(
    segments: Sequence[GenerationSegment],
    *,
    shots: Sequence[Mapping[str, Any]],
    start: int,
    end: int,
    assets: _PlanningAssets,
    operations: Sequence[VideoOperation],
    profiles: Sequence[VideoModelProfile],
    director: bool,
    boundaries: Mapping[str, str],
    merge_after: set[str],
) -> str | None:
    for segment in segments[start + 1 : end]:
        if segment.source_shot_id in boundaries:
            return boundaries[segment.source_shot_id]
    # Check the entire candidate, since cutaways can separate two looks.
    selected: dict[str, str] = {}
    for segment in segments[start:end]:
        for character, look in assets.looks.get(segment.source_shot_id, ()):
            if selected.setdefault(character, look) != look:
                if end == start + 1:
                    return f"同一镜中角色 {character} 关联多套造型，请只保留一套"
                return f"角色 {character} 换装，前后造型需分开生成"
    profile = profiles[start]
    if not director and any(
        operations[index] != operations[start] for index in range(start, end)
    ):
        return "相邻镜头的输入模式不同"
    if director and any(
        opening_asset_id(shot)
        or (_continuity_value(shot, "first_frame") and not independent_opening(shot))
        or _continuity_value(shot, "last_frame")
        for shot in shots[start + 1 : end]
    ):
        return "下一镜指定了独立帧"
    if profile.max_reference_images is not None:
        refs = set().union(*(assets.refs[s.source_shot_id] for s in segments[start:end]))
        # Opening frames occupy a slot even when their file will be extracted
        # later. An explicit composition already present in the refs counts once.
        opening_id = None
        slots = len(refs)
        model = profile.model_id
        limit = profile.max_reference_images
        h3_short = False
        if model == H3_PER_CALL_MODEL:
            duration = request_duration_seconds(
                profile, sum(s.recommended_content_duration_seconds or 0 for s in segments[start:end])
            )
            h3_short = bool(duration and duration <= 15)
            if h3_short:
                limit = min(limit, H3_SHORT_REFERENCE_LIMIT)
        if model in {MUSE_VIDEO_MODEL, H3_PER_CALL_MODEL, H3_VIDEO_MODEL, LUMEN_H3_STITCH} and (
            operations[start] == "image_to_video"
        ):
            opening_id = opening_asset_id(shots[start])
            if segments[start].segment_index > 1 or not opening_id or opening_id not in refs:
                slots += 1
        if slots > limit:
            # Match the ordered assembler. Optional scene/prop context can move
            # to the prompt, but identities, required props and the actual
            # opening always need an image, even across an uncuttable action.
            compact = model in {H3_VIDEO_MODEL, LUMEN_H3_STITCH, MUSE_VIDEO_MODEL} or (
                h3_short and profile.verification_status == "verified"
            )
            if compact:
                slots -= len((refs & assets.optional) - {opening_id})
            if slots > limit:
                return f"需要 {slots} 张引用图，当前模式上限为 {limit} 张"
    if end - start > 1:
        enforce_limits = (
            director
            or profile.verification_status
            or profile.contract_source == "verified_override"
            or any(
                seg.source_shot_id in merge_after for seg in segments[start : end - 1]
            )
        )
        if enforce_limits and (
            not profile.supports_multi_shot_prompt
            or (profile.max_narrative_beats_per_unit is not None
                and end - start > profile.max_narrative_beats_per_unit)
        ):
            return f"当前模式最多合拍 {profile.max_narrative_beats_per_unit if profile.supports_multi_shot_prompt else 1} 镜"
        for index in range(start, end - 1):
            if (
                segments[index].segment_count > 1
                or segments[index + 1].segment_count > 1
            ):
                return "长动作已拆分，逐段接力"
            if shots[index].get("scene_id") != shots[index + 1].get(
                "scene_id"
            ) or shots[index + 1].get("predecessor_shot_id"):
                return "下一镜切换场次或另有指定前序"
            if (
                shots[index].get("can_merge_with_next") is not True
                and segments[index].source_shot_id not in merge_after
            ):
                return "导演已指定在此分组"
    return None


def _singleton_partition(
    shots: Sequence[Mapping[str, Any]],
) -> tuple[tuple[int, int], ...]:
    return tuple((index, index + 1) for index in range(len(shots)))


def _segment_boundary_allows_split(
    left_shot: Mapping[str, Any],
    right_shot: Mapping[str, Any],
    left_segment: GenerationSegment,
    right_segment: GenerationSegment,
) -> bool:
    # A no-split constraint belongs to one beat.  It prevents that beat from
    # being divided into multiple adapted segments; it must not force the next
    # beat into the same provider request.  The latter is especially important
    # for models that only support one beat per call.
    if left_segment.source_shot_id != right_segment.source_shot_id:
        return left_shot.get("can_end_unit") is not False
    return not _shot_cannot_split(left_shot) or _auto_split_overlong_shot(left_shot)


def _segments_for_shot(
    shot: Mapping[str, Any],
    *,
    all_shots: Sequence[Mapping[str, Any]],
    profile: VideoModelProfile,
    relay_profile: VideoModelProfile | None,
    director: bool,
    storyboard_revision: str,
    sequence_start: int,
    confirmed_beats: Sequence[Mapping[str, Any]] | None,
    series_bible: Mapping[str, Any] | None,
    adaptation_planner: GenerateAdaptation | None,
) -> tuple[list[GenerationSegment], list[GenerationPlanIssue]]:
    duration = _recommended_duration(shot)
    fixed = maximum_duration_seconds(profile)
    if (
        not duration
        or not fixed
        or duration <= fixed + 1e-8
        or _duration_minimum(shot) <= fixed
    ):
        return [
            _deterministic_segment(
                shot,
                profile=profile,
                storyboard_revision=storyboard_revision,
                sequence=sequence_start,
            )
        ], []

    if _shot_cannot_split(shot) and (director or not _auto_split_overlong_shot(shot)):
        return [], [
            GenerationPlanIssue(
                code="beat_cannot_split",
                message=(
                    "该故事节拍长于当前模型单次时长且被标记为不可拆分；"
                    "请更换更长时长模型或修改故事节拍。"
                ),
                shot_id=str(shot["id"]),
            )
        ]
    relay_cap = maximum_duration_seconds(relay_profile or profile)
    if not relay_cap or (
        relay_profile
        and (
            not relay_profile.supports_start_frame
            or relay_profile.verification_status in {"pending", "unsupported"}
        )
    ):
        return [], [
            GenerationPlanIssue(
                code="operation_unverified",
                shot_id=str(shot["id"]),
                message="长动作拆分后需要已验证的首帧接力模式。",
            )
        ]
    segment_count = 1 + math.ceil(round((duration - fixed) / relay_cap, 9))
    first_duration = min(
        fixed, max(duration / segment_count, duration - (segment_count - 1) * relay_cap)
    )
    continuation_duration = (duration - first_duration) / (segment_count - 1)
    if adaptation_planner is None:
        return [], [
            GenerationPlanIssue(
                code="video_generation_adaptation_required",
                message="超长故事节拍需要完成视频生成适配规划后才能创建任务。",
                shot_id=str(shot["id"]),
            )
        ]

    beat_id = str(shot.get("beat_id") or shot["id"])
    normalized_beats = _confirmed_beat_context(confirmed_beats, all_shots)
    current_index = next(
        (
            index
            for index, beat in enumerate(normalized_beats)
            if str(beat.get("id") or "") == beat_id
        ),
        -1,
    )
    current_beat = (
        normalized_beats[current_index] if current_index >= 0 else _beat_from_shot(shot)
    )
    previous_beat = normalized_beats[current_index - 1] if current_index > 0 else None
    next_beat = (
        normalized_beats[current_index + 1]
        if 0 <= current_index < len(normalized_beats) - 1
        else None
    )
    beat_content_hash = stable_hash(
        {
            "current_beat": current_beat,
            "storyboard_shot": _adaptation_shot_payload(shot),
        }
    )
    immutable_story_facts = _immutable_story_facts(shot, current_beat)
    immutable_story_facts_hash = stable_hash(immutable_story_facts)
    requested_segment_ids = [
        _stable_segment_id(
            storyboard_revision=storyboard_revision,
            shot=shot,
            profile_revision=profile.profile_revision,
            beat_content_hash=beat_content_hash,
            segment_index=index,
            segment_count=segment_count,
        )
        for index in range(1, segment_count + 1)
    ]
    request = VideoGenerationAdaptationRequest(
        storyboard_revision=storyboard_revision,
        beat_content_hash=beat_content_hash,
        model_id=profile.model_id,
        profile_revision=profile.profile_revision,
        call_duration_seconds=fixed,
        segment_count=segment_count,
        requested_segment_ids=requested_segment_ids,
        source_beat_id=beat_id,
        source_shot_id=str(shot["id"]),
        confirmed_beats=normalized_beats,
        current_beat=current_beat,
        previous_beat=previous_beat,
        next_beat=next_beat,
        storyboard_shot=_adaptation_shot_payload(shot),
        series_bible=dict(series_bible or {}),
        immutable_story_facts=immutable_story_facts,
        immutable_story_facts_hash=immutable_story_facts_hash,
    )
    adapted = validate_adaptation_result(request, adaptation_planner(request))
    result: list[GenerationSegment] = []
    for offset, adapted_segment in enumerate(adapted.segments):
        result.append(
            GenerationSegment(
                id=adapted_segment.id,
                source_shot_id=adapted_segment.source_shot_id,
                source_beat_id=adapted_segment.source_beat_id,
                sequence=sequence_start + offset,
                segment_index=adapted_segment.segment_index,
                segment_count=adapted_segment.segment_count,
                recommended_content_duration_seconds=continuation_duration
                if offset
                else first_duration,
                prompt=adapted_segment.prompt,
                transition=(
                    _shot_transition(shot)
                    if adapted_segment.segment_index == 1
                    else "continuous"
                ),
                continuity_requirements=adapted_segment.continuity_requirements,
                start_state=adapted_segment.start_state,
                action_progress=adapted_segment.action_progress,
                end_state=adapted_segment.end_state,
            )
        )
    return result, []


def _deterministic_segment(
    shot: Mapping[str, Any],
    *,
    profile: VideoModelProfile,
    storyboard_revision: str,
    sequence: int,
) -> GenerationSegment:
    beat_id = str(shot.get("beat_id") or shot["id"])
    prompt = str(shot.get("prompt") or shot.get("beat") or "").strip()
    if not prompt:
        raise ValueError("generation segment prompt must not be empty")
    beat_content_hash = stable_hash(_adaptation_shot_payload(shot))
    staging = shot.get("staging") or {}
    return GenerationSegment(
        id=_stable_segment_id(
            storyboard_revision=storyboard_revision,
            shot=shot,
            profile_revision=profile.profile_revision,
            beat_content_hash=beat_content_hash,
            segment_index=1,
            segment_count=1,
        ),
        source_shot_id=str(shot["id"]),
        source_beat_id=beat_id,
        sequence=sequence,
        segment_index=1,
        segment_count=1,
        recommended_content_duration_seconds=_recommended_duration(shot),
        prompt=prompt,
        transition=_shot_transition(shot),
        continuity_requirements=_continuity_requirements(shot),
        start_state=str(
            staging.get("start_state")
            or _continuity_value(shot, "scene_state")
            or f"Established state before {beat_id}"
        ),
        action_progress=prompt,
        end_state=str(staging.get("end_state") or f"Established state after {beat_id}"),
    )


def _normalize_generation_segments(
    value: Any,
    *,
    source_shots: Sequence[Mapping[str, Any]],
    source_segment_ids: Any,
    storyboard_revision: str,
    profile_revision: str,
    sequence_start: int,
    legacy_unit_id: str,
) -> list[GenerationSegment]:
    raw_segments = (
        value
        if isinstance(value, list) and value
        else [
            {
                "shot_id": str(shot["id"]),
                "beat_id": str(shot.get("beat_id") or shot["id"]),
                "prompt": str(shot.get("prompt") or shot.get("beat") or "legacy beat"),
                "recommended_duration_seconds": _recommended_duration(shot),
                "transition": _shot_transition(shot),
            }
            for shot in source_shots
        ]
    )
    frozen_ids = (
        [str(item) for item in source_segment_ids]
        if isinstance(source_segment_ids, list)
        else []
    )
    if frozen_ids and len(frozen_ids) != len(raw_segments):
        raise ValueError("protected unit source segments do not match prompt segments")
    result: list[GenerationSegment] = []
    for offset, raw_value in enumerate(raw_segments):
        if not isinstance(raw_value, Mapping):
            raise ValueError("protected unit prompt segment is invalid")  # noqa: TRY004 - API maps malformed plans to 422
        raw = dict(raw_value)
        if {
            "id",
            "source_shot_id",
            "source_beat_id",
            "sequence",
            "segment_index",
            "segment_count",
            "recommended_content_duration_seconds",
            "prompt",
            "transition",
            "continuity_requirements",
            "start_state",
            "action_progress",
            "end_state",
        }.issubset(raw):
            result.append(GenerationSegment.model_validate(raw))
            continue
        shot_id = str(raw.get("source_shot_id") or raw.get("shot_id") or "")
        beat_id = str(raw.get("source_beat_id") or raw.get("beat_id") or shot_id)
        prompt = str(raw.get("prompt") or "").strip() or "Legacy generated beat"
        segment_id = (
            frozen_ids[offset]
            if frozen_ids
            else "segment-legacy-"
            + _hash(
                {
                    "unit_id": legacy_unit_id,
                    "shot_id": shot_id,
                    "beat_id": beat_id,
                    "offset": offset,
                    "storyboard_revision": storyboard_revision,
                    "profile_revision": profile_revision,
                }
            )[:24]
        )
        result.append(
            GenerationSegment(
                id=segment_id,
                source_shot_id=shot_id,
                source_beat_id=beat_id,
                sequence=_safe_int(raw.get("sequence"), sequence_start + offset),
                segment_index=_safe_int(raw.get("segment_index"), 1),
                segment_count=_safe_int(raw.get("segment_count"), 1),
                recommended_content_duration_seconds=_positive_number(
                    raw.get("recommended_content_duration_seconds")
                    or raw.get("recommended_duration_seconds")
                ),
                prompt=prompt,
                transition=str(raw.get("transition") or "cut"),
                continuity_requirements=[
                    str(item)
                    for item in raw.get("continuity_requirements", [])
                    if str(item).strip()
                ],
                start_state=str(raw.get("start_state") or "Legacy start state"),
                action_progress=str(raw.get("action_progress") or prompt),
                end_state=str(raw.get("end_state") or "Legacy end state"),
            )
        )
    return result


def _stable_segment_id(
    *,
    storyboard_revision: str,
    shot: Mapping[str, Any],
    profile_revision: str,
    beat_content_hash: str,
    segment_index: int,
    segment_count: int,
) -> str:
    return (
        "segment-"
        + _hash(
            {
                "storyboard_revision": storyboard_revision,
                "source_shot_id": str(shot["id"]),
                "source_beat_id": str(shot.get("beat_id") or shot["id"]),
                "shot_version": _safe_int(shot.get("version"), 1),
                "profile_revision": profile_revision,
                "beat_content_hash": beat_content_hash,
                "segment_index": segment_index,
                "segment_count": segment_count,
            }
        )[:24]
    )


def _confirmed_beat_context(
    confirmed_beats: Sequence[Mapping[str, Any]] | None,
    shots: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    if confirmed_beats:
        return [dict(beat) for beat in confirmed_beats]
    return [_beat_from_shot(shot) for shot in shots]


def _beat_from_shot(shot: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(shot.get("beat_id") or shot["id"]),
        "summary": str(shot.get("beat") or shot.get("prompt") or ""),
        "recommended_duration_seconds": _recommended_duration(shot),
        "duration_range_seconds": shot.get("duration_range_seconds"),
        "can_merge_with_next": shot.get("can_merge_with_next") is True,
        "must_complete_action": shot.get("must_complete_action") is True,
        "must_preserve_emotion": shot.get("must_preserve_emotion") is True,
        "cannot_split_reason": shot.get("cannot_split_reason"),
    }


def _adaptation_shot_payload(shot: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: shot.get(key)
        for key in (
            "id",
            "version",
            "beat_id",
            "beat",
            "prompt",
            "scene_id",
            "characters",
            "location",
            "props",
            "asset_ids",
            "shot_intent",
            "shot_language",
            "dialogue",
            "measured_dialogue_seconds",
            "continuity",
            "recommended_duration_seconds",
            "duration_range_seconds",
            "must_complete_action",
            "must_preserve_emotion",
            "cannot_split_reason",
        )
    }


def _immutable_story_facts(
    shot: Mapping[str, Any], current_beat: Mapping[str, Any]
) -> list[str]:
    values = [
        str(current_beat.get("summary") or "").strip(),
        str(shot.get("beat") or "").strip(),
        str(shot.get("prompt") or "").strip(),
        "characters=" + ",".join(str(item) for item in shot.get("characters", [])),
        "scene=" + str(shot.get("scene_id") or shot.get("location") or ""),
        "props=" + ",".join(str(item) for item in shot.get("props", [])),
    ]
    return list(dict.fromkeys(value for value in values if value and value != "="))


def _shot_cannot_split(shot: Mapping[str, Any]) -> bool:
    return bool(
        shot.get("cannot_split") is True
        or shot.get("must_complete_action") is True
        or shot.get("must_preserve_emotion") is True
    )


def _auto_split_overlong_shot(shot: Mapping[str, Any]) -> bool:
    duration = _recommended_duration(shot)
    return (
        not shot.get("cannot_split")
        and duration is not None
        and duration > _AUTO_SPLIT_THRESHOLD_SECONDS
    )


def _continuity_value(shot: Mapping[str, Any], key: str) -> Any:
    continuity = shot.get("continuity")
    return continuity.get(key) if isinstance(continuity, Mapping) else None


def _shot_transition(
    shot: Mapping[str, Any],
) -> Literal["continuous", "cut", "match_cut"]:
    if independent_opening(shot):
        return "cut"
    if _continuity_value(shot, "boundary") == "same_angle_continue":
        return "continuous"
    mode = _continuity_value(shot, "mode")
    return (
        "continuous"
        if mode == "carry"
        else "match_cut"
        if mode == "match_cut"
        else "cut"
    )


def _continuity_requirements(shot: Mapping[str, Any]) -> list[str]:
    requirements = [
        str(value).strip()
        for value in (
            _continuity_value(shot, "composition"),
            _continuity_value(shot, "subject_pose"),
            _continuity_value(shot, "gaze"),
            _continuity_value(shot, "motion_direction"),
            _continuity_value(shot, "lighting"),
            _continuity_value(shot, "scene_state"),
            shot.get("cannot_split_reason"),
        )
        if str(value or "").strip()
    ]
    return requirements


def _new_unit(
    segments: Sequence[GenerationSegment],
    shots: Sequence[Mapping[str, Any]],
    *,
    provider: str,
    model_id: str,
    operation: VideoOperation,
    profile: VideoModelProfile,
    requested_duration_seconds: float | None,
) -> GenerationUnit:
    source_shot_ids = list(
        dict.fromkeys(segment.source_shot_id for segment in segments)
    )
    source_beat_ids = list(
        dict.fromkeys(segment.source_beat_id for segment in segments)
    )
    source_segment_ids = [segment.id for segment in segments]
    shots_by_id = {str(shot["id"]): shot for shot in shots}
    canonical = {
        "provider": provider,
        "model_id": model_id,
        "operation": operation,
        "profile_revision": profile.profile_revision,
        "source_shot_ids": source_shot_ids,
        "source_shot_versions": [
            _safe_int(shots_by_id[shot_id].get("version"), 1)
            for shot_id in source_shot_ids
        ],
        "source_segment_ids": source_segment_ids,
        "requested_duration_seconds": requested_duration_seconds,
    }
    unit_id = "unit-" + _hash(canonical)[:24]
    return GenerationUnit(
        id=unit_id,
        revision=1,
        status="planned",
        shot_ids=source_shot_ids,
        source_shot_ids=source_shot_ids,
        source_beat_ids=source_beat_ids,
        source_segment_ids=source_segment_ids,
        prompt_segments=list(segments),
        provider=provider,
        model_id=model_id,
        operation=operation,
        requested_duration_seconds=requested_duration_seconds,
        timeline_duration_seconds=requested_duration_seconds,
        profile=profile,
    )


def _source_beat_ids(
    shots: Sequence[Mapping[str, Any]], value: Any = None
) -> list[str]:
    if isinstance(value, list) and value:
        return list(dict.fromkeys(str(beat_id) for beat_id in value))
    return list(dict.fromkeys(str(shot.get("beat_id") or shot["id"]) for shot in shots))


def _profile_for_operation(
    override: VideoModelProfile | None,
    *,
    provider: str,
    model_id: str,
    operation: VideoOperation,
    profile_resolver: ProfileResolver | None,
) -> VideoModelProfile:
    if override is not None and override.operation == operation:
        return override
    return _resolve_profile(
        profile_resolver,
        model_id=model_id,
        operation=operation,
        provider=provider,
    )


def _resolve_profile(
    resolver: ProfileResolver | None,
    *,
    model_id: str,
    operation: VideoOperation,
    provider: str,
) -> VideoModelProfile:
    if resolver is not None:
        return resolver(model_id, operation, provider)
    return video_model_profile(model_id, operation, provider=provider)


def _shot_operation(
    shot: Mapping[str, Any], override: VideoOperation | None
) -> VideoOperation:
    return override or operation_for_shot(shot)


def _operation_value(value: Any) -> VideoOperation:
    if value in {
        "text_to_video",
        "image_to_video",
        "first_last_frame_to_video",
        "extend",
    }:
        return value
    return "text_to_video"


def _profile_issues(
    unit: GenerationUnit, *, director: bool, inherits_tail: bool
) -> list[GenerationPlanIssue]:
    profile = unit.profile
    result: list[GenerationPlanIssue] = []
    if profile.verification_status in {"pending", "unsupported"}:
        result.append(
            GenerationPlanIssue(
                code="operation_unverified",
                message="该模式未验证或不支持，请先试拍或切换模式。",
                unit_id=unit.id,
            )
        )
    if profile.duration_mode == "unknown":
        result.append(
            GenerationPlanIssue(
                code="video_model_contract_unknown",
                message=(
                    "管理员尚未为当前视频模型配置单次生成时长，无法创建付费生成任务。"
                ),
                shot_id=unit.source_shot_ids[0],
                unit_id=unit.id,
            )
        )
    needs_start = inherits_tail or unit.operation in {
        "image_to_video",
        "first_last_frame_to_video",
    }
    needs_end = unit.operation == "first_last_frame_to_video"
    if (director or profile.verification_status) and (
        (needs_start and not profile.supports_start_frame)
        or (needs_end and not profile.supports_end_frame)
    ):
        result.append(
            GenerationPlanIssue(
                code="operation_unverified",
                unit_id=unit.id,
                message="当前模式不能绑定需要的首帧或末帧，请切换已验证的模式。",
            )
        )
        return result
    if (
        unit.operation in {"image_to_video", "first_last_frame_to_video"}
        and not profile.supports_start_frame
    ):
        result.append(
            GenerationPlanIssue(
                code="video_model_start_frame_reference_guided",
                message=(
                    "当前通道没有已验证的原生首帧控制；生成时只能将首帧作为"
                    "独立参考图，无法保证严格首帧对齐。"
                ),
                shot_id=unit.source_shot_ids[0],
                unit_id=unit.id,
            )
        )
    if unit.operation == "first_last_frame_to_video" and not profile.supports_end_frame:
        result.append(
            GenerationPlanIssue(
                code="video_model_end_frame_reference_guided",
                message=(
                    "当前通道没有已验证的原生尾帧控制；生成时只能将尾帧作为"
                    "独立参考图，无法保证严格尾帧对齐。"
                ),
                shot_id=unit.source_shot_ids[0],
                unit_id=unit.id,
            )
        )
    return result


def _adaptation_options(
    *, issues: Sequence[GenerationPlanIssue], mismatch: bool
) -> list[str]:
    codes = {issue.code for issue in issues}
    options: list[str] = []
    unresolved_blocker = bool(codes.intersection(_BLOCKING_ISSUES))
    if mismatch and not unresolved_blocker:
        options.extend(
            [
                "accept_longer_duration",
                "revise_or_merge_storyboard",
                "choose_compatible_model",
                # Compatibility alias for the current Phase 4 API and UI.
                "accept_model_duration",
                "revise_storyboard",
            ]
        )
    else:
        options.append("choose_compatible_model")
    if unresolved_blocker:
        options.extend(["revise_or_merge_storyboard", "revise_storyboard"])
    if any(code.endswith("_reference_guided") for code in codes):
        options.append("use_reference_frame_guidance")
    if "beat_cannot_split" in codes:
        options.extend(["choose_longer_duration_model", "revise_narrative_beat"])
    if "video_generation_adaptation_required" in codes:
        options.append("run_video_generation_adaptation")
    return list(dict.fromkeys(options))


def _validate_exact_coverage(
    requested_segment_ids: Sequence[str], units: Sequence[GenerationUnit]
) -> None:
    coverage = Counter(
        segment_id for unit in units for segment_id in unit.source_segment_ids
    )
    expected = Counter(requested_segment_ids)
    if coverage != expected:
        raise ValueError(
            "generation units must cover every generation segment exactly once"
        )


def _plan_hash_payload(
    *,
    storyboard_revision: str,
    provider: str,
    model_id: str,
    operation: VideoOperation | None,
    target: float | None,
    shots: Sequence[Mapping[str, Any]],
    units: Sequence[GenerationUnit],
    protected_ids: Sequence[str],
    requested_regeneration_ids: Sequence[str],
    confirmed_strategy: ConfirmedStrategy | None,
) -> dict[str, Any]:
    return {
        "storyboard_revision": storyboard_revision,
        "provider": provider,
        "model_id": model_id,
        "operation": operation,
        "target_duration_seconds": target,
        "shots": [
            {
                "id": str(shot["id"]),
                "beat_id": str(shot.get("beat_id") or shot["id"]),
                "version": _safe_int(shot.get("version"), 1),
            }
            for shot in shots
        ],
        "protected_generation_unit_ids": list(protected_ids),
        "requested_regeneration_unit_ids": list(requested_regeneration_ids),
        "confirmed_strategy": (
            confirmed_strategy
            if confirmed_strategy == "accept_longer_duration"
            else None
        ),
        "units": [
            {
                "id": unit.id,
                "revision": unit.revision,
                "status": unit.status,
                "provider": unit.provider,
                "model_id": unit.model_id,
                "operation": unit.operation,
                "profile_revision": unit.profile.profile_revision,
                "source_shot_ids": unit.source_shot_ids,
                "source_beat_ids": unit.source_beat_ids,
                "source_segment_ids": unit.source_segment_ids,
                "requested_duration_seconds": unit.requested_duration_seconds,
                "replaces_unit_id": unit.replaces_unit_id,
                "predecessor_unit_id": unit.predecessor_unit_id,
                "timeline_duration_seconds": unit.timeline_duration_seconds,
            }
            for unit in units
        ],
    }


def _desired_durations(
    shots: Sequence[Mapping[str, Any]], target_hint: float | None
) -> list[float | None]:
    values = [_recommended_duration(shot) for shot in shots]
    unspecified = [index for index, value in enumerate(values) if value is None]
    target = _positive_number(target_hint)
    if target is None or not unspecified:
        return values
    remaining = target - sum(value or 0 for value in values)
    if remaining <= 0:
        return values
    weights = [_content_weight(shots[index]) for index in unspecified]
    weight_total = sum(weights)
    for index, weight in zip(unspecified, weights, strict=True):
        values[index] = remaining * weight / weight_total
    return values


def _dialogue_end(shot: Mapping[str, Any]) -> float:
    return max(
        [
            _positive_number(shot.get("measured_dialogue_seconds")) or 0,
            *(
                _positive_number(line.get("end_seconds")) or 0
                for line in shot.get("dialogue") or []
                if isinstance(line, Mapping)
            ),
        ]
    )


def _recommended_duration(shot: Mapping[str, Any]) -> float | None:
    return (
        max(
            _positive_number(shot.get("recommended_duration_seconds")) or 0,
            _dialogue_end(shot),
        )
        or None
    )


def _duration_minimum(shot: Mapping[str, Any]) -> float:
    duration_range = shot.get("duration_range_seconds")
    if isinstance(duration_range, (list, tuple)) and duration_range:
        minimum = _positive_number(duration_range[0])
        if minimum:
            return max(minimum, _dialogue_end(shot))
    return _recommended_duration(shot) or 0


def _duration_maximum(shot: Mapping[str, Any]) -> float | None:
    limits = shot.get("duration_range_seconds")
    return (
        _positive_number(limits[1])
        if isinstance(limits, (list, tuple)) and len(limits) > 1
        else None
    )


def _adjust_to_target(
    shots: list[Mapping[str, Any]], target: float
) -> list[Mapping[str, Any]]:
    """Distribute over the director's available slack using cumulative microseconds."""
    # The weighted estimate for an unspecified shot is only a starting point.
    # Fit it to the shot's own range before distributing remaining slack.
    desired = []
    normalized = []
    for shot, estimate in zip(shots, _desired_durations(shots, target), strict=True):
        if _recommended_duration(shot) is None:
            seconds = max(
                _duration_minimum(shot),
                min(estimate or 0, _duration_maximum(shot) or math.inf),
            )
            if seconds:
                shot = dict(shot, recommended_duration_seconds=seconds)
        normalized.append(shot)
        desired.append(_recommended_duration(shot) or 0)
    shots = normalized
    if not all(desired):
        return shots
    delta = target - sum(desired)
    if abs(delta) < 1e-8:
        return shots
    slack: list[float] = []
    for shot, seconds in zip(shots, desired, strict=True):
        if delta < 0:
            slack.append(max(0, seconds - _duration_minimum(shot)))
        else:
            slack.append(max(0, (_duration_maximum(shot) or seconds) - seconds))
    if not sum(slack):
        return shots
    fraction = max(-1.0, min(1.0, delta / sum(slack)))
    adjusted = []
    available = previous = 0.0
    for shot, seconds, room in zip(shots, desired, slack, strict=True):
        available += room
        change = round(available * fraction, 6)
        adjusted.append(
            dict(
                shot, recommended_duration_seconds=round(seconds + change - previous, 6)
            )
        )
        previous = change
    return adjusted


def _content_weight(shot: Mapping[str, Any]) -> float:
    text = " ".join(
        str(shot.get(key) or "") for key in ("beat", "prompt", "shot_intent")
    )
    word_count = len(text.split())
    action_bonus = 4 if shot.get("must_complete_action") else 0
    return float(max(1, word_count + action_bonus))


def _storyboard_revision(storyboard: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        storyboard,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _hash(value: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _positive_number(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 and math.isfinite(parsed) else None


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _optional_string(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None
