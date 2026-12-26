from __future__ import annotations

import math
import re
from typing import Any

from server.app.lianjing import assess_evidence
from server.app.script_dialogue import script_evidence, speaker_identity


def evaluate_storyboard_consistency(
    series_bible: dict[str, Any],
    storyboard: dict[str, Any],
) -> dict[str, Any]:
    characters = {
        character.get("id"): character
        for character in series_bible.get("characters", [])
        if character.get("id")
    }
    assets = {
        asset.get("id"): asset
        for asset in series_bible.get("assets", [])
        if asset.get("id")
    }
    shots = storyboard.get("shots", [])
    issues: list[dict[str, Any]] = []

    if "review_issues" in storyboard:
        storyboard["review_issues"] = review_board_script(
            series_bible.get("project_brief", ""), storyboard
        )
        issues.extend(storyboard["review_issues"])

    previous_aspect_ratio = None
    previous_visual_style = None
    for shot in shots:
        shot_id = shot.get("id")
        prompt = str(shot.get("prompt", ""))

        for character_id in shot.get("characters", []):
            character = characters.get(character_id)
            if character is None:
                issues.append(
                    _issue(
                        shot_id,
                        "error",
                        "unknown_character",
                        f"Shot references unknown character '{character_id}'.",
                    )
                )
                continue

            visual_lock = str(character.get("visual_lock", "")).strip()
            if (
                character.get("locked")
                and visual_lock
                and not _prompt_carries_visual_lock(prompt, character, visual_lock)
            ):
                issues.append(
                    _issue(
                        shot_id,
                        "warning",
                        "missing_visual_lock",
                        f"Locked character {character.get('name', character_id)} is missing visual lock.",
                    )
                )

        if not shot.get("location"):
            issues.append(
                _issue(
                    shot_id,
                    "warning",
                    "missing_location",
                    "Shot has no location.",
                )
            )

        shot_language = shot.get("shot_language") or {}
        if not shot_language.get("shot_size") or not shot_language.get(
            "camera_movement"
        ):
            issues.append(
                _issue(
                    shot_id,
                    "warning",
                    "missing_shot_language",
                    "Shot is missing shot size or camera movement.",
                )
            )

        for asset_id in shot.get("asset_ids", []) or []:
            if asset_id not in assets:
                issues.append(
                    _issue(
                        shot_id,
                        "error",
                        "unknown_asset",
                        f"Shot references unknown asset '{asset_id}'.",
                    )
                )

        aspect_ratio = shot.get("aspect_ratio")
        if (
            previous_aspect_ratio
            and aspect_ratio
            and aspect_ratio != previous_aspect_ratio
        ):
            issues.append(
                _issue(
                    shot_id,
                    "warning",
                    "aspect_ratio_shift",
                    "Adjacent shots change aspect ratio.",
                )
            )
        if aspect_ratio:
            previous_aspect_ratio = aspect_ratio

        visual_style = shot.get("visual_style")
        if (
            previous_visual_style
            and visual_style
            and visual_style != previous_visual_style
        ):
            issues.append(
                _issue(
                    shot_id,
                    "warning",
                    "visual_style_shift",
                    "Adjacent shots change visual style.",
                )
            )
        if visual_style:
            previous_visual_style = visual_style

    score = max(0, 100 - sum(_penalty(issue["severity"]) for issue in issues))
    if "review_issues" in storyboard:
        evidence = assess_evidence()
        issues.append(
            _issue(
                None,
                "info",
                "media_not_verified",
                (
                    f"成片动作与画面{evidence['video']}，对白与口型{evidence['audio']}，接力尾帧{evidence['tail']}。"
                    "请检查动作是否重复、对白是否完整，并对照采用出点与下一镜开场。"
                ),
            )
        )
        for index, shot in enumerate(shots):
            history = shot.get("history") or []
            if not history or history[-1].get("source") != "prompt_edit":
                continue
            sid = shot["id"]
            following = [
                item["id"]
                for i, item in enumerate(shots)
                if item.get("predecessor_shot_id") == sid
                or (
                    not item.get("predecessor_shot_id")
                    and i == index + 1
                    and (item.get("continuity") or {}).get("inherit_previous_tail")
                )
            ]
            scope = (
                "。若末态变化，请复核接力镜头 " + "、".join(following)
                if following
                else ""
            )
            issues.append(
                _issue(
                    sid,
                    "info",
                    "revision_scope",
                    (
                        f"镜头 {sid} 的文字已修订，需核对所在单元{scope}。重做前先检查已采用版本和剪辑点。"
                    ),
                )
            )
    return {"score": score, "issues": issues}


def apply_consistency_scores(
    storyboard: dict[str, Any], report: dict[str, Any]
) -> dict[str, Any]:
    penalties_by_shot: dict[str, int] = {}
    for issue in report.get("issues", []):
        shot_id = issue.get("shot_id")
        if shot_id:
            penalties_by_shot[shot_id] = penalties_by_shot.get(shot_id, 0) + _penalty(
                issue.get("severity")
            )
    for shot in storyboard.get("shots", []):
        shot["consistency_score"] = max(
            0, 100 - penalties_by_shot.get(shot.get("id"), 0)
        )
    return storyboard


def _issue(
    shot_id: str | None, severity: str, code: str, message: str
) -> dict[str, str | None]:
    return {
        "shot_id": shot_id,
        "severity": severity,
        "code": code,
        "message": message,
    }


def _prompt_carries_visual_lock(
    prompt: str,
    character: dict[str, Any],
    visual_lock: str,
) -> bool:
    normalized_prompt = prompt.casefold()
    if visual_lock.casefold() in normalized_prompt:
        return True

    identity_anchors = {
        str(character.get(key) or "").strip().casefold() for key in ("id", "name")
    } - {""}
    if not any(anchor in normalized_prompt for anchor in identity_anchors):
        return False

    lock_without_identity = visual_lock.casefold()
    for anchor in identity_anchors:
        lock_without_identity = lock_without_identity.replace(anchor, " ")

    cues: set[str] = set()
    for fragment in re.split(r"[\s,，。;；:：、/]+", lock_without_identity):
        compact = fragment.strip()
        if len(compact) < 3:
            continue
        cues.add(compact)
        if not compact.isascii():
            cues.update(compact[index : index + 3] for index in range(len(compact) - 2))
    return any(cue in normalized_prompt for cue in cues)


def _penalty(severity: str | None) -> int:
    if severity == "error":
        return 25
    if severity == "warning":
        return 10
    return 0


def _timing_issues(shot, directions):
    from server.app.script_pacing import (
        expressive,
        implausible_rate,
        overlap_allowed,
        spoken_count,
    )

    measured = shot.get("measured_dialogue_seconds")
    duration = shot.get("recommended_duration_seconds")
    sid = shot["id"]
    previous_start = unmarked_end = 0.0
    for n, (line, direction) in enumerate(
        zip(shot["dialogue"], directions, strict=True), 1
    ):
        start, end = line.get("start_seconds"), line.get("end_seconds")
        prefix = f"镜头 {sid} 第 {n} 句"
        if measured and (start is None or end is None):
            continue
        if (
            start is None
            or end is None
            or not math.isfinite(start)
            or not math.isfinite(end)
            or start < 0
            or end <= start
            or (duration and end > duration)
        ):
            yield {
                **_issue(
                    sid,
                    "error",
                    "dialogue_time",
                    prefix + "需有完整、正向且不越镜的发声区间。",
                ),
                "line_number": n,
            }
            continue
        overlap = overlap_allowed(direction)
        if start < previous_start - 1e-9:
            yield {
                **_issue(
                    sid,
                    "error",
                    "dialogue_order",
                    prefix + f"起始时间早于前句 {previous_start - start:.3f} 秒。",
                ),
                "line_number": n,
            }
        elif start < unmarked_end - 1e-9 and not overlap:
            yield {
                **_issue(
                    sid,
                    "error",
                    "dialogue_overlap",
                    prefix
                    + f"与前句重叠 {unmarked_end - start:.3f} 秒，原文未要求叠声。",
                ),
                "line_number": n,
            }
        previous_start = max(previous_start, start)
        if not overlap:
            unmarked_end = max(unmarked_end, end)
        count = spoken_count(line["text"])
        if measured or expressive(direction):
            continue
        rate = count / (end - start)
        if implausible_rate(count, end - start):
            yield {
                **_issue(
                    sid,
                    "error",
                    "dialogue_speed",
                    prefix
                    + f"语速约 {rate:.2f} 字/秒，"
                    + (
                        "短句发声时间不足。"
                        if count < 10
                        else "需在 2.8～6 字/秒之间。"
                    ),
                ),
                "line_number": n,
            }


def review_board_script(script: str, board: dict[str, Any]) -> list[dict[str, Any]]:
    """Use the plan's saved rule version for every recheck, including local patches."""
    return review_script(
        script,
        board.get("shots", []),
        pacing_version=board.get("pacing_version"),
        max_unit_seconds=board.get("max_unit_seconds"),
    )


def review_script(
    script: str,
    shots: list[dict[str, Any]],
    *,
    pacing_version: int | None = None,
    max_unit_seconds: float | None = None,
) -> list[dict[str, Any]]:
    """Consume contiguous speech fragments in shot order, once per source occurrence."""
    speech, unlabelled = script_evidence(script)
    remaining = {}
    for i, raw in enumerate(filter(str.strip, script.splitlines()), 1):
        remaining[i] = []
        cursor = 0
        for source in speech[i]:
            # A performance note belongs only to the phrase it introduces.
            direction = ""
            if pacing_version == 1:
                start = raw.find(source.text, cursor)
                if start >= 0:
                    direction = raw[cursor:start]
                    cursor = start + len(source.text)
            remaining[i].append((source, source.text, direction))
    covered = set()
    issues = []
    seen = set()
    for shot in shots:
        sid = shot["id"]
        if sid in seen:
            issues.append(_issue(sid, "error", "duplicate_shot", "镜号重复。"))
        seen.add(sid)
        indices = shot.get("source_paragraphs") or []
        if not indices or not all(i in speech for i in indices):
            issues.append(
                _issue(sid, "warning", "invalid_paragraph", "请核对原文段号。")
            )
        covered.update(indices)
        duration = shot.get("recommended_duration_seconds")
        limits = shot.get("duration_range_seconds")
        if duration and limits and not limits[0] <= duration <= limits[1]:
            issues.append(
                _issue(
                    sid,
                    "error",
                    "duration_out_of_range",
                    (
                        f"镜头 {sid} 的 {duration} 秒超出导演范围 {limits[0]}～{limits[1]} 秒，需确认边界。"
                    ),
                )
            )
        directions = []
        for line in shot.get("dialogue", []):
            direction = ""
            text = line["text"]
            speaker = speaker_identity(line.get("speaker", ""))
            candidates = [
                i
                for i in indices
                if remaining.get(i) and remaining[i][0][1].startswith(text)
            ]
            if candidates:
                index = next(
                    (
                        i
                        for i in candidates
                        if speaker_identity(remaining[i][0][0].speaker or "") == speaker
                    ),
                    candidates[0],
                )
                source, rest, direction = remaining[index].pop(0)
                if source.speaker and speaker_identity(source.speaker) != speaker:
                    issues.append(
                        _issue(
                            sid,
                            "error",
                            "dialogue_speaker_mismatch",
                            f"第 {index} 段说话人应为{source.speaker}，请核对：{text}",
                        )
                    )
                if tail := rest[len(text) :]:
                    remaining[index].insert(0, (source, tail, direction))
            else:
                # Unmarked free prose may be assigned as narration or inner voice.
                match = next(
                    (
                        i
                        for i in indices
                        if not speech.get(i) and text in unlabelled.get(i, "")
                    ),
                    None,
                )
                if match is None:
                    issues.append(
                        _issue(
                            sid,
                            "error",
                            "dialogue_mismatch",
                            f"原句缺失、改写或重复：{text}",
                        )
                    )
                else:
                    unlabelled[match] = unlabelled[match].replace(text, "", 1)
            if pacing_version == 1:
                directions.append(direction)
                continue
            start, end = line.get("start_seconds"), line.get("end_seconds")
            if end is not None and (
                end <= (start or 0) or (duration and end > duration)
            ):
                issues.append(
                    _issue(
                        sid,
                        "error",
                        "dialogue_time",
                        "对白发声区间超出镜头或顺序有误。",
                    )
                )
        if directions:
            issues.extend(_timing_issues(shot, directions))
    for index, phrases in remaining.items():
        if index not in covered:
            issues.append(
                _issue(
                    None, "warning", "unmapped_paragraph", f"第 {index} 段未关联分镜。"
                )
            )
        for source, text, _ in phrases:
            reason = "引文待复核" if source.ambiguous else f"{source.speaker}台词缺失"
            issues.append(
                _issue(
                    None,
                    "warning",
                    "missing_dialogue",
                    f"第 {index} 段{reason}：{text}",
                )
            )
    from server.app.staging_review import review_staging

    issues.extend(review_staging(script, shots))
    if pacing_version == 1 and max_unit_seconds:
        from server.app.script_pacing import unit_timing_issues

        issues.extend(unit_timing_issues(shots, max_unit_seconds))
    return issues
