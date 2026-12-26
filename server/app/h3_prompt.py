"""Compact MiniMax H3 direction from the frozen unit and actual attachment order."""

import re

from server.app.video_catalog import LUMEN_H3_STITCH
from server.app.staging_review import blocking_notes, voice_notes
from server.app.generation_units.continuity import should_inherit_tail
from server.app.generation_units.prompt import (
    compile_generation_unit_prompt,
    generation_unit_prompt_contract,
)


def _sentence(value):
    text = str(value or "").strip()
    return text + "。" if text and text[-1] not in "。！？.!?…”" else text


def _context(compiled, unit, shots):
    # Only the generic compiler sees the series bible. Recover its named locks,
    # and retain any additional free text instead of imposing a character limit.
    if not compiled.startswith("GENERATION UNIT CONTRACT\n"):
        return "", {}, compiled
    generated = set(compile_generation_unit_prompt(unit, shots).splitlines())
    locks = {}
    extra = []
    style = ""
    for line in compiled.splitlines():
        if line.startswith("Shared style lock: "):
            style = line.removeprefix("Shared style lock: ")
        elif line.startswith("Shared character locks: "):
            for entry in line.removeprefix("Shared character locks: ").split("; "):
                name, sep, lock = entry.partition(": ")
                if sep and lock != "preserve established identity and appearance":
                    locks[name] = lock
        elif line not in generated and not line.startswith(
            ("Shared scene locks: ", "Shared asset locks: ")
        ):
            extra.append(line)
    return style, locks, "\n".join(extra)


def _references(rows, assets, locks, *, lumen=False, relay=True, subjects=False):
    phrases = []
    characters = False
    actor = 0
    for row in rows:
        index = row["image_index"]
        number = f"<Picture {index}>" if lumen or subjects else f"图{index}"
        role = row["role"]
        asset = assets.get(row.get("asset_id")) or {}
        label = asset.get("label") or asset.get("name")
        if role == "start_frame":
            phrases.append(
                f"首帧严格承接{number}的构图、站位、动作、道具与光线，接着演，不重演前一动作。"
                if relay else f"开场按{number}确定机位、站位和光线，人物身份按各自造型图。"
            )
        elif role == "end_frame":
            phrases.append(f"末帧自然落到{number}的构图和姿态。")
        elif role == "character":
            characters = True
            actor += 1
            if subjects:
                number = f"<Subject {actor}> as {number}"
            name = label or "人物"
            sheet = "五视图" if "五视图" in str(asset.get("prompt")) else "造型参考"
            lock = locks.pop(name, "")
            phrases.append(
                _sentence(f"{number}为{name}的{sheet}" + ("，" + lock if lock else ""))
            )
        elif role == "scene":
            phrases.append(f"{number}为{label or '场景'}，沿用空间布局和光线。")
        elif role == "prop":
            phrases.append(f"{number}为{label or '道具'}，保持外形与材质。")
    phrases.extend(_sentence(f"{name}，{lock}") for name, lock in locks.items())
    if characters:
        phrases.append(
            "每张人物图中的各角度均为同一人，正反打保持五官、发型、衣着及配饰一致。全程单画面，不展示设定图、分屏或分身。"
        )
    return "".join(phrases)


def _span(start, end):
    return f"{start:g}至{end:g}秒"


def _dialogue(segment, text, names):
    lines = []
    for line in segment["dialogue"]:
        start, end = line.get("start_seconds"), line.get("end_seconds")
        offset = segment["start_seconds"]
        timing = (
            _span(offset + start, offset + end) + "，"
            if start is not None and end is not None
            else ""
        )
        note = voice_notes(line)
        if line.get("source") == "dub":
            lines.append(timing + "此句后期配音，现场不生成人声。" + note)
            continue
        words = str(line.get("text") or "").strip()
        if not words:
            continue
        speaker = line.get("speaker", "")
        speaker = names.get(speaker, speaker)
        delivery = line.get("direction") or line.get("performance") or ""
        voice = (
            speaker + delivery
            if re.search("旁白|画外音|内心|独白", speaker)
            else speaker + delivery + "说"
        )
        if line.get("voice_kind") in ("inner", "offscreen", "narration"):
            mode = {"inner": "心声", "offscreen": "画外音", "narration": "旁白"}[line["voice_kind"]]
            voice = speaker + (mode if mode not in speaker else "") + delivery
        if words in text:
            lines.append(f"{timing}{voice}上述原句，仅一次。")
        elif segment.get("staging") and segment.get("subject_tags"):
            lines.append(f"{timing}{voice} <d>[Chinese]{words}</d>。")
        else:
            lines.append(f"{timing}{voice}：“{words}”")
        if note:
            lines.append(note)
    return "".join(lines)


_SIZE = {
    "extreme_wide": "大远景",
    "wide": "远景",
    "medium_wide": "中远景",
    "medium": "中景",
    "medium_close": "中近景",
    "close_up": "特写",
    "extreme_close_up": "大特写",
    "over_shoulder": "过肩镜头",
    "insert": "插入镜头",
    "establishing": "建立镜头",
}
_MOVE = {
    "static": "固定机位",
    "pan_left": "左摇",
    "pan_right": "右摇",
    "tilt_up": "上摇",
    "tilt_down": "下摇",
    "dolly_in": "推近",
    "dolly_out": "拉远",
    "tracking_left": "左移跟拍",
    "tracking_right": "右移跟拍",
    "crane_up": "升镜",
    "crane_down": "降镜",
    "handheld": "手持",
    "steadicam": "稳定器跟拍",
    "whip_pan": "甩镜",
    "orbital": "环绕",
    "zoom_in": "变焦推近",
    "zoom_out": "变焦拉远",
    "rack_focus": "转焦",
}


def _camera(language, prompt):
    # Camera defaults are inferred. Do not contradict explicit framing in prose.
    if not re.search("远景|全景|中景|近景|特写|过肩", prompt):
        yield _SIZE.get(language.get("shot_size"))
    if not re.search("固定|稳定|跟随|推近|拉远|摇|跟拍|手持摄影|运镜|环绕", prompt):
        yield _MOVE.get(language.get("camera_movement"))
    if language.get("lens_mm") and not re.search(
        r"\d+\s*(mm|毫米)", prompt, re.IGNORECASE
    ):
        yield f"{language['lens_mm']}mm镜头"


def _beat(segment, shot, names, *, first, single_take, scene, relay):
    text = segment["prompt"]
    history = shot.get("history") or []
    if (
        segment["segment_count"] == 1
        and history
        and history[-1].get("source") == "prompt_edit"
        and shot.get("prompt")
    ):
        text = shot["prompt"]
    transition = segment["transition"]
    lead = ""
    if first and relay and not single_take and "反打" in text:
        lead = "短暂承接后切至反打，"
    if not first:
        if single_take or transition == "continuous" and segment["segment_count"] > 1:
            lead = "不切镜，"
        elif transition == "match_cut":
            lead = "匹配剪辑，"
        elif transition == "continuous":
            lead = "动作衔接，按指定机位继续，"
        else:
            lead = "" if re.search("切到|切至|切入|切换", text) else "切到下一镜，"
    start, end = segment["start_seconds"], segment["end_seconds"]
    timing = _span(start, end) + "，" if end > start else ""
    context = list(_camera(segment["shot_language"], text))
    if scene and scene != shot.get("scene_id"):
        context.append(scene)
    context.extend(segment["props"])
    context.extend(names[c] for c in shot.get("characters", []) if c in names)
    before, after = segment["start_state"], segment["end_state"]
    if not before.startswith("Established state before "):
        context.append(before)
    context.extend(segment["continuity_requirements"])
    details = "，".join(
        dict.fromkeys(
            s
            for s in context
            if s and s not in text and s.replace("的", "") not in text
        )
    )
    if (
        segment["action_progress"] not in (text, segment["prompt"])
        and segment["action_progress"] not in text
    ):
        text = _sentence(text) + segment["action_progress"]
    result = timing + lead + blocking_notes(segment.get("staging")) + (details + "，" if details else "") + _sentence(text)
    result += _dialogue(segment, text, names)
    if (
        after
        and not after.startswith("Established state after ")
        and after not in result
    ):
        result += _sentence("最后" + after)
    if segment["must_complete_action"]:
        result += "动作完整做完。"
    if segment["must_preserve_emotion"]:
        result += "保持情绪连贯。"
    return result


def _lumen_parts(lines, segments, duration, image_rows):
    """Keep one request and one timeline, with two separately parsed prompts."""
    # Prefer a shot boundary where neither part exceeds 15 seconds.
    boundaries = [
        s["end_seconds"] for s in segments
        if duration - 15 <= s["end_seconds"] <= 15
    ]
    cut = min(boundaries, key=lambda t: abs(t - duration / 2), default=duration // 2)
    first = [f"第1段（{_span(0, cut)}）。", lines[0]]
    refs = "、".join(f"<Picture {row['image_index']}>" for row in image_rows)
    second = [f"第2段（{_span(cut, duration)}）。承接前段末帧，不重演动作或对白。"]
    if refs:
        second.append(f"沿用{refs}的角色造型和场景设定，以前段末帧为起点。")
    untimed = not segments[-1]["end_seconds"]
    for i, (segment, beat) in enumerate(zip(segments, lines[1:], strict=True)):
        start, end = segment["start_seconds"], segment["end_seconds"]
        if untimed:
            (first if i < (len(segments) + 1) // 2 else second).append(beat)
        elif start >= cut:
            second.append(beat)
        elif end <= cut:
            first.append(beat)
        else:
            first.append("跨段长镜，以下为全片时间，本段仅演至" + f"{cut:g}秒。" + beat)
            second.append(f"延续上一镜至{end:g}秒，保持动作和口型连续。")
    return [*first, "---", *second]


def build_h3_prompt(
    *,
    compiled_prompt: str,
    generation_unit: dict,
    source_shots: list[dict],
    image_rows: list[dict],
    assets: dict,
) -> str:
    """Use the same source/segment validation and clock as the normal compiler."""
    unit = {**generation_unit}
    unit.setdefault("source_shot_ids", [s["id"] for s in source_shots])
    contract = generation_unit_prompt_contract(unit, source_shots)
    style, locks, extra = _context(compiled_prompt, unit, source_shots)
    shots = {s["id"]: s for s in source_shots}
    names = {
        a["character_id"]: a["label"]
        for a in assets.values()
        if a.get("character_id") and a.get("label")
    }
    segments = contract["segments"]
    duration = contract["requested_duration_seconds"]
    if len(segments) == 1 and not segments[0]["end_seconds"] and duration:
        segments[0]["end_seconds"] = duration
    relay = any(r["role"] == "start_frame" for r in image_rows)
    lumen = unit.get("model_id") == LUMEN_H3_STITCH
    staged = any(shot.get("staging") for shot in source_shots)
    subjects = staged and not lumen
    relay = relay and (not staged or should_inherit_tail(unit, source_shots[0]))
    lines = [_sentence(style) + _references(
        image_rows, assets, locks, lumen=lumen, relay=relay, subjects=subjects,
    )]
    if staged:
        lines[0] += "各切点延续现场底噪；只按标注发声，不加旁白、配乐、字幕或水印。"
        if unit.get("predecessor_unit_id") and not relay:
            lines[0] += "新机位独立起幅，保持上段站位、持物手与光向。"
        for segment in segments:
            segment["subject_tags"] = subjects
    single_take = any(
        re.search(r"一镜到底|全程不切镜|one continuous take", s, re.IGNORECASE)
        for s in (style, extra, *(segment["prompt"] for segment in segments))
    )
    previous_scene = None
    for i, segment in enumerate(segments):
        shot = shots[segment["shot_id"]]
        scene = shot.get("location")
        for aid in shot.get("asset_ids") or []:
            asset = assets.get(aid) or {}
            if asset.get("character_id") and asset.get("label"):
                names[asset["character_id"]] = asset["label"]
        lines.append(
            _beat(
                segment,
                shot,
                names,
                scene=scene
                if scene and scene != previous_scene and scene not in lines[0]
                else None,
                relay=relay,
                first=i == 0,
                single_take=single_take,
            )
        )
        previous_scene = scene
    end = segments[-1]["end_seconds"]
    if unit.get("model_id") == LUMEN_H3_STITCH and duration and duration >= 16:
        # Only the stitch boundary may be a standalone separator.
        separator = re.compile(r"(?m)^[ \t]*---[ \t]*\r?$")
        lines = _lumen_parts([separator.sub("", line) for line in lines], segments, duration, image_rows)
        extra = separator.sub("", extra)
    if end and duration and duration > end + 1e-6:
        lines.append(f"{_span(end, duration)}，保持末尾姿态，不新增动作或对白。")
    if extra and extra not in "\n".join(lines):
        lines.append(extra)
    return "\n".join(filter(None, lines))
