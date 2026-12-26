"""Deterministic timing hints for the director. No provider, media or billing calls."""

import itertools
import math
import re
from collections import Counter
from copy import deepcopy

from server.app.script_dialogue import analyze_script, speaker_identity


def spoken_count(text: str) -> int:
    return sum(ch.isalnum() for ch in text)


def _direction(text: str) -> str:
    # An imperative in a character's dialogue is not an acting instruction.
    return re.split(r"[：:“「『\"]", text, maxsplit=1)[0]


def overlap_allowed(direction: str) -> bool:
    return bool(
        re.search(
            r"齐声|异口同声|同时(?:喊|说|开口|发声)|抢话|叠声|叠音|众声|七嘴八舌|打断",
            _direction(direction),
        )
    )


def expressive(direction: str) -> bool:
    return bool(
        re.search(
            r"拖长|拖音|哽咽|抽泣|啜泣|哭腔|口吃|断断续续|一字一顿|打断|极快|极慢|结巴",
            _direction(direction),
        )
    )


def speech_window(text: str, direction: str) -> tuple[float, float, float]:
    """Minimum, working estimate, and upper guide, including in-line breaths."""
    size = spoken_count(text)
    acting = _direction(direction)
    if size < 5:
        hold = min(2, text.count("——")) * 0.65
        center = max(0.5, size / 3.5) + hold
        return round(center * 0.65, 2), round(center, 2), round(center + 0.8, 2)
    if re.search("哽咽|抽泣|啜泣|迟疑|犹豫|结巴|一字一顿", acting):
        low, pace, high = 2.5, 3, 3.5
    elif re.search("紧急|急促|厉喝|急喊|大吼", acting):
        low, pace, high = 5, 5.4, 6
    elif re.search("训斥|争吵|愤怒|恼羞|怒|冷厉|凶狠", acting):
        low, pace, high = 4.5, 5, 5.5
    elif re.search("冷静|平静|平缓|平淡|沉稳|陈述|低沉|缓缓|没有起伏", acting):
        low, pace, high = 3.5, 3.75, 4
    else:
        low, pace, high = 4, 4.25, 4.5
    return tuple(round(size / rate, 2) for rate in (high, pace, low))


def pacing_guide(script: str, cleanup: dict | None) -> list[list]:
    lines = [s.strip() for s in script.splitlines() if s.strip()]
    dialogue = {
        row[0]
        for row in (cleanup or {}).get("marks", [])
        if row[1] in ("对白", "心声", "旁白")
    }
    hints = []
    for i, evidence in analyze_script(script).items():
        if (
            not evidence
            and i in dialogue
            and any(
                row[0] == i and row[1] in ("心声", "旁白")
                for row in (cleanup or {}).get("marks", [])
            )
        ):
            phrase_text = lines[i - 1]
            hints.append(
                [
                    i,
                    1,
                    spoken_count(phrase_text),
                    *speech_window(phrase_text, phrase_text),
                ]
            )
        cursor = 0
        for order, phrase in enumerate(evidence, 1):
            sentence = lines[i - 1]
            start = sentence.find(phrase.text, cursor)
            direction = sentence[cursor:start] if start >= 0 else ""
            if start >= 0:
                cursor = start + len(phrase.text)
            if phrase.ambiguous and i not in dialogue:
                continue
            hints.append(
                [
                    i,
                    order,
                    spoken_count(phrase.text),
                    *speech_window(phrase.text, direction),
                ]
            )
    return hints


PACING_INSTRUCTIONS = """
【表演计时与切点】先根据逐句发声时间排演，再切机位。speech_windows 每行是
[原文段号,段内引句序号,发音字数,参考短秒数,建议发声秒数,参考长秒数]。只给原文中确需发声的句子配音。
优先贴近建议发声秒数，角色语气与动作有明确依据可微调。普通中文每秒4至4.5字，冷静3.5至4，争吵4.5至5.5，紧急5至6，
哽咽2.5至3.5。单字、尖叫与拖音单独估时。禁止把长台词塞进余下的一两秒，禁止为凑整故意慢读。
每句必须给出镜内起止秒，小数可用。非明确抢话或齐声不得重叠。对白跨反应镜头时连续说完，原句按语义停顿分开，禁止重复字词。
动作、字幕与说话能同时发生就并行，取结束最晚者。只在判断改变、悬念或动作落点额外停顿。
单个生成单元的时长上限见 max_unit_seconds（若有）。任何单镜、连续不可拆的镜组都不能超过该值，长台词在语义停顿切分。
短镜保留原时长，可在一单元内连续切多个机位。同场一般 can_merge_with_next=true，can_end_unit=true；
只有动作确实不能在镜尾交接才设 can_end_unit=false。可以尾帧接力的站稳、亮出道具、说完一句均可切单元。
镜数按内容决定，无默认镜数限制。切点保留人物方位、动作进度和道具状态。返回前按原文逐句检查秒数和覆盖。
"""


def unit_timing_issues(shots: list[dict], maximum: float) -> list[dict]:
    """Catch impossible continuous takes before any paid image or clip work."""
    issues = []
    first = 0
    floor = 0.0
    for pos, shot in enumerate(shots):
        bounds = shot.get("duration_range_seconds")
        length = shot.get("recommended_duration_seconds") or 0
        speech_end = max(
            (l.get("end_seconds") or 0 for l in shot.get("dialogue", [])), default=0
        )
        floor += max(
            bounds[0] if bounds else length,
            speech_end,
            shot.get("measured_dialogue_seconds") or 0,
        )
        if shot.get("can_end_unit") is False and pos < len(shots) - 1:
            continue
        if floor > maximum + 1e-8:
            label = str(shots[first]["id"])
            if pos > first:
                label += f" 至 {shot['id']}"
            issues.append(
                {
                    "shot_id": shot["id"],
                    "severity": "error",
                    "code": "unit_duration",
                    "message": f"镜头 {label} 至少需要 {floor:g} 秒，超出单次 {maximum:g} 秒上限。请在动作落点或语义停顿处增加切点。",
                }
            )
        first, floor = pos + 1, 0.0
    return issues


def implausible_rate(size: int, seconds: float) -> bool:
    if size < 10:
        # A short exclamation may be held, but a full question cannot fit in 20 ms.
        return size > 0 and seconds < size / 8 - 1e-9
    return not (2.8 - 1e-9 <= size / seconds <= 6 + 1e-9)


def _restore_suffix(shot: dict, evidence: dict, occurrences: Counter) -> None:
    """Only complete a verbatim, unambiguous prefix of a single attributed source."""
    indices = shot.get("source_paragraphs") or []
    lines = shot.get("dialogue") or []
    if len(indices) != 1 or len(lines) != 1 or occurrences[indices[0]] != 1:
        return
    phrases = evidence.get(indices[0], [])
    if len(phrases) != 1 or not phrases[0].speaker or phrases[0].ambiguous:
        return
    original = phrases[0]
    line = lines[0]
    if (
        speaker_identity(original.speaker) == speaker_identity(line["speaker"])
        and spoken_count(line["text"]) >= 4
        and original.text.startswith(line["text"])
        and line["text"].endswith(("。", "！", "？", "!", "?"))
    ):
        line["text"] = original.text


def _retime_lines(shot: dict, paragraphs: list[str], restored: bool) -> None:
    # Work only on the first director pass. Preserve every pause and action tail.
    lines = shot.get("dialogue") or []
    changes = []
    shift = previous = 0.0
    for line in lines:
        start, end = line.get("start_seconds"), line.get("end_seconds")
        if start is None or end is None or end <= start:
            return
        text = line["text"]
        source = next(
            (
                paragraphs[i - 1]
                for i in shot.get("source_paragraphs", [])
                if 0 < i <= len(paragraphs) and text in paragraphs[i - 1]
            ),
            None,
        )
        if not source or expressive(source) or overlap_allowed(source):
            return
        gap = max(previous - start, 0)
        if gap > 0.5:  # Ambiguous interruption or simultaneous delivery.
            return
        shift += gap
        size = spoken_count(text)
        duration = end - start
        if restored or implausible_rate(size, duration):
            duration = speech_window(text, source)[1]
        changes.append((round(start + shift, 5), round(start + shift + duration, 5)))
        shift += duration - (end - start)
        previous = end
    if not changes or previous > shot["recommended_duration_seconds"]:
        return
    for line, (start, end) in zip(lines, changes, strict=True):
        line.update(start_seconds=start, end_seconds=end)
    if abs(shift) > 1e-6:
        total = round(shot["recommended_duration_seconds"] + shift, 5)
        bounds = shot.get("duration_range_seconds") or [total, total]
        shot["duration_range_seconds"] = [
            max(min(total, bounds[0]), changes[-1][1]),
            max(total, bounds[1]),
        ]
        shot["recommended_duration_seconds"] = total


def _speech_cuts(lines: list[dict], length: float, maximum: float) -> list[float]:
    """Find real word boundaries. Never synthesize text for a cut."""

    candidates = []
    last = 0
    for line in lines:
        a, b, text = line.get("start_seconds"), line.get("end_seconds"), line["text"]
        if a is None or b is None or not last <= a < b <= length:
            return []
        last = b
        candidates.extend((a, b))
        size = spoken_count(text)
        if not size:
            continue
        count = 0
        for char in text:
            count += char.isalnum()
            if char in "，。！？；、：,!?;" and 0 < count < size:
                candidates.append(round(a + (b - a) * count / size, 5))
    cuts = [0.0]
    while length - cuts[-1] > maximum + 1e-8:
        remaining = length - cuts[-1]
        ideal = cuts[-1] + remaining / math.ceil(remaining / maximum)
        options = [x for x in candidates if cuts[-1] + 0.1 < x <= cuts[-1] + maximum]
        if not options:
            return []
        cuts.append(min(options, key=lambda x: abs(x - ideal)))
    return cuts + [length]


def _clip_lines(lines: list[dict], start: float, end: float) -> list[dict]:
    result = []
    for line in lines:
        a, b = line["start_seconds"], line["end_seconds"]
        if b <= start or a >= end:
            continue
        text = line["text"]
        size = spoken_count(text)
        # A split inside a line must match the exact same punctuation boundary.
        left, right = 0, len(text)
        count = 0
        for pos, char in enumerate(text, 1):
            count += char.isalnum()
            if char in "，。！？；、：,!?;" and 0 < count < size:
                mark = round(a + (b - a) * count / size, 5)
                if a < start == mark:
                    left = pos
                if end < b and end == mark:
                    right = pos
        result.append(
            {
                **line,
                "text": text[left:right],
                "start_seconds": round(max(a - start, 0), 5),
                "end_seconds": round(min(b, end) - start, 5),
            }
        )
    return result


def prepare_first_pass(shots: list[dict], script: str, context: dict) -> list[dict]:
    """Keep target/strict, locked or measured performances unchanged."""
    if (
        context.get("pacing_version") != 1
        or context.get("duration_policy") != "director"
    ):
        return shots

    maximum = context.get("max_unit_seconds")
    paragraphs = [s.strip() for s in script.splitlines() if s.strip()]
    used = {shot["id"] for shot in shots}
    evidence = analyze_script(script)
    occurrences = Counter(i for s in shots for i in s.get("source_paragraphs", []))
    tails = {}
    result = []
    for shot in shots:
        result.append(shot)
        if not shot.get("recommended_duration_seconds") or any(
            shot.get(key)
            for key in (
                "measured_dialogue_seconds",
                "locked",
                "output_path",
                "output_url",
                "must_complete_action",
                "must_preserve_emotion",
                "cannot_split_reason",
                "cannot_split",
            )
        ):
            continue
        original = [line["text"] for line in shot.get("dialogue", [])]
        _restore_suffix(shot, evidence, occurrences)
        _retime_lines(
            shot,
            paragraphs,
            original != [line["text"] for line in shot.get("dialogue", [])],
        )
        length = shot["recommended_duration_seconds"]
        if not maximum or length <= maximum or not shot.get("dialogue"):
            continue
        lines = shot["dialogue"]
        if (shot.get("duration_range_seconds") or [length])[0] <= maximum and all(
            (line.get("end_seconds") or length) <= maximum for line in lines
        ):
            shot["recommended_duration_seconds"] = maximum
            continue
        if shot.get("can_end_unit") is False or any(
            shot.get("continuity", {}).get(key) for key in ("first_frame", "last_frame")
        ):
            continue
        cuts = _speech_cuts(lines, length, maximum)
        if not cuts:
            continue
        groups = [_clip_lines(lines, a, b) for a, b in itertools.pairwise(cuts)]
        if any(not group for group in groups) or (
            "".join(line["text"] for group in groups for line in group)
            != "".join(line["text"] for line in lines)
        ):
            continue
        result.pop()
        for i, group in enumerate(groups):
            part = deepcopy(shot)
            duration = round(cuts[i + 1] - cuts[i], 5)
            part.update(
                dialogue=group,
                recommended_duration_seconds=duration,
                duration_range_seconds=[duration, duration],
                can_end_unit=True,
            )
            if i:
                number = i + 1
                ident = f"{shot['id'][:110]}_p{number}"
                while ident in used:
                    number += 1
                    ident = f"{shot['id'][:110]}_p{number}"
                used.add(ident)
                tails[shot["id"]] = ident
                part["id"] = ident
                part.pop("predecessor_shot_id", None)
                part["continuity"].update(mode="carry", inherit_previous_tail=True)
                if part.get("staging"):
                    part["continuity"]["boundary"] = "same_angle_continue"
                    part["staging"].update(start_state="", props_in={}, move_evidence="",
                                           opening_characters=part["staging"]["visible_characters"])
            if i < len(groups) - 1:
                part["can_merge_with_next"] = False
                if part.get("staging"):
                    part["staging"].update(end_state="", props_out={})
            part["prompt"] = (
                f"同一段表演的第 {i + 1}/{len(groups)} 段，仅表演本段台词对应的动作，"
                "从前段落点接续，不重复或提前演完整场。整场调度参考：" + shot["prompt"]
            )
            result.append(part)
    for i, shot in enumerate(result, 1):
        shot["index"] = i
        if shot.get("predecessor_shot_id") in tails:
            shot["predecessor_shot_id"] = tails[shot["predecessor_shot_id"]]
    return result
