"""Continuity of the written plan only. Never infer that a rendered clip was seen."""

from collections import defaultdict
import re

from server.app.script_dialogue import script_evidence, speaker_identity


def _source(shot, paragraphs):
    return " ".join(
        paragraphs[i - 1] for i in shot.get("source_paragraphs") or []
        if isinstance(i, int) and 0 < i <= len(paragraphs)
    )


def _scene(shot):
    return (shot.get("episode_number"), shot.get("scene_id") or shot["id"])


def complete_handoffs(shots, script):
    """Carry only known facts through the same scene; never override a given cue."""
    scenes = {}
    paragraphs = [line.strip() for line in script.splitlines() if line.strip()]
    for shot in shots:
        stage = shot.get("staging")
        key = _scene(shot)
        if not stage:
            scenes.pop(key, None)
            continue
        if (shot.get("continuity") or {}).get("boundary") == "scene_first_shot":
            scenes.pop(key, None)
        positions, props, last, previous_cast = scenes.get(key, ({}, {}, "", []))
        cast = stage.get("visible_characters") or []
        opening = stage.get("opening_characters", cast)
        editable = not (shot.get("locked") or shot.get("output_url") or shot.get("output_path"))
        if editable and last and not stage.get("start_state"):
            # On a cutaway an unnamed gesture still belongs to the earlier
            # subject. Never give the listener the speaker's pose or props.
            if set(previous_cast) == set(opening):
                stage["start_state"] = last
            else:
                subject = "、".join(previous_cast) or "空镜"
                stage["start_state"] = f"上拍落点（{subject}，不重演）{last}"[:2000]
        start = stage.get("props_in") or {}
        end = stage.get("props_out") or {}
        if editable:
            for prop in dict.fromkeys([*(shot.get("props") or []), *end]):
                if prop in props and prop not in start:
                    start[prop] = props[prop]
            stage["props_in"] = start
            if not stage.get("start_state") and start:
                stage["start_state"] = "、".join(f"{k}→{v}" for k, v in start.items())[:2000]
        # Unchanged props can omit an exit. Don't infer ownership from the
        # person in focus; touching an object is not necessarily picking it up.
        props.update(start)
        props.update(end)
        current = stage.get("positions") or {}
        if editable:
            evidence = stage.get("move_evidence")
            if evidence and evidence not in _source(shot, paragraphs):
                stage["move_evidence"] = ""
            if not stage.get("move_evidence"):
                for name in opening:
                    if name in positions and name not in current:
                        # Over-the-shoulder foreground and shot size are camera
                        # choices. Only inherit the side, not that framing.
                        position = positions[name]
                        side = _side(position)
                        current[name] = (
                            "画面" + side
                            if side and re.search("肩线|前景|后景|近景|中景|远景", position)
                            else position
                        )
            stage["positions"] = current
        positions.update(current)
        scenes[key] = positions, props, stage.get("end_state") or "", cast


def _side(label):
    if "左" in label and "右" not in label:
        return "左"
    if "右" in label and "左" not in label:
        return "右"
    return None


def _holder(label):
    # Only compare explicit hand or surface claims. Free descriptions can
    # use different names for the same physical state.
    match = re.search(r"([左右])手", label)
    if match:
        return match[0]
    if re.search("桌上|桌面|桌中央|地上|地面", label):
        return "已放下"
    return None


def review_staging(script, shots):
    if not any(s.get("staging") or any(d.get("line_id") for d in s.get("dialogue") or []) for s in shots):
        return []
    evidence, prose = script_evidence(script)
    indexed = {
        f"{paragraph}.{index}": line.text
        for paragraph, lines in evidence.items()
        for index, line in enumerate(lines, 1)
    }
    issues = []
    groups = defaultdict(list)
    scenes = {}
    paragraphs = [line.strip() for line in script.splitlines() if line.strip()]
    last_line = (0, 0)
    last_sid = {}
    for shot in shots:
        sid = shot["id"]
        stage = shot.get("staging") or {}
        def report(code, message, severity="warning", shot_id=sid):
            issues.append(dict(code=code, shot_id=shot_id, severity=severity, message=message))

        visible = set(stage.get("visible_characters") or [])
        if set(stage.get("opening_characters") or []) - visible:
            report("opening_cast", "开场人物未列入本镜入画名单，请核对。")
        for line in shot.get("dialogue") or []:
            key = line.get("line_id")
            if key:
                match = re.fullmatch(r"([1-9][0-9]{0,6})[.]([1-9][0-9]{0,6})", str(key))
                if not match:
                    report("line_binding", "原句编号格式有误。", "error")
                    continue
                order = tuple(map(int, match.groups()))
                if order < last_line:
                    report("line_order", f"原句 {key} 与前句的顺序不一致。", "error")
                last_line = order
                if (order[0] not in (shot.get("source_paragraphs") or [])
                    or (key not in indexed and not (order[1] == 1 and order[0] in prose))):
                    report("line_binding", f"原句 {key} 与当前原文段落不匹配。", "error")
                groups[key].append(line["text"])
                last_sid[key] = sid
            if line.get("voice_kind") == "onscreen":
                who = speaker_identity(line["speaker"])
                if who in (line.get("silent_characters") or []):
                    report("speaker_silenced", f"{who} 同时被指定发声和静默。", "error")
                if who not in visible:
                    report("speaker_visibility", f"核对{who}是否为画外发声。")
        key = _scene(shot)
        if (shot.get("continuity") or {}).get("boundary") == "scene_first_shot":
            scenes.pop(key, None)
        positions, props = scenes.setdefault(key, ({}, {}))
        for actor, pos in (stage.get("positions") or {}).items():
            old = _side(positions.get(actor, ""))
            move = stage.get("move_evidence") or ""
            if old and _side(pos) and _side(pos) != old and not (
                move and move in _source(shot, paragraphs) and (actor in move or len(visible) == 1)
            ):
                report("axis_change", f"{actor}由画面{old}侧变到{_side(pos)}侧，请核对走位或越轴。")
            positions[actor] = pos
        for prop, state in (stage.get("props_in") or {}).items():
            previous = props.get(prop, "")
            if _holder(previous) and _holder(state) and _holder(previous) != _holder(state):
                report("prop_handoff", f"{prop}上次落点为「{previous}」，本镜起态为「{state}」，请核对交接。")
            props[prop] = state
        props.update(stage.get("props_out") or {})
    for key, pieces in groups.items():
        if key in indexed and "".join(pieces) != indexed[key]:
            issues.append(dict(code="line_coverage", shot_id=last_sid[key], severity="error",
                               message=f"原句 {key} 跨镜拼接有重复、遗漏或改写。"))
    return issues


def blocking_notes(stage):
    """A compact rendering of facts that can vary inside a single unit."""
    if not stage:
        return ""
    parts = []
    visible = stage.get("visible_characters") or []
    opening = stage.get("opening_characters", visible)
    if visible:
        parts.append("入画仅限" + "、".join(visible))
    if visible and opening != visible:
        parts.append("开场画内为" + ("、".join(opening) or "空景"))
    for field, label in (("positions", "站位"), ("gaze", "视线"), ("props_in", "道具起态"), ("props_out", "道具落点")):
        entries = stage.get(field) or {}
        if entries:
            detail = "、".join(f"{k}→{v}" for k, v in entries.items())
            if field != "props_in" or detail != stage.get("start_state"):
                parts.append(label + detail)
    if stage.get("silent_characters"):
        parts.append("、".join(stage["silent_characters"]) + "全拍静默，不对口型")
    return "。".join(parts) + "。" if parts else ""


def voice_notes(line):
    notes = []
    if line.get("voice_kind") in {"inner", "narration", "offscreen"}:
        notes.append({"inner":"内心声", "narration":"旁白", "offscreen":"画外音"}[line["voice_kind"]] + "，不做人物口型")
    if line.get("silent_characters"):
        notes.append("、".join(line["silent_characters"]) + "听此句时闭嘴")
    return "。".join(notes) + "。" if notes else ""
