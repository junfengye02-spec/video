"""Bind director cues to script occurrences and the people actually in frame."""

import re

from server.app.script_dialogue import script_evidence, speaker_identity

STAGING_SCHEMA = """
【回合、逐拍调度与原句绑定】每个 shot 是一拍，按同一交锋或连续动作给相邻拍相同 round_id，不许跨场。保留自然反应与动作的时长，不均分，不必一拍一单。
每镜补充以下字段，方位与道具用原名，值写短语，没变化时只写变动项，空项省略。
"round_id":"r1","staging":{"start_state":"甲右手持封","end_state":"信封落桌，手已松",
"positions":{"甲":"左","乙":"右"},"gaze":{"甲":"乙","乙":"信封"},"props_in":{"信封":"甲右手"},"props_out":{"信封":"桌中央"}}
characters 只列本拍入画角色，角色中途出现时另给 staging.opening_characters（零秒入画姓名数组）。实质换位时给 staging.move_evidence（原文片段）。
continuity.boundary 缺省 auto，场首 scene_first_shot，同机位衔接 same_angle_continue；仅明确需要独立新机位的跨单元反打填 cut_or_reverse，单元内正反打仍可合拍。
对白以 script_lines 为索引，每行 [line_id,说话人,声源,原句]，编号为字符串“段号.段内句序”。相同词句也按编号依次使用。
dialogue 数组仅写 {"line_id":"3.1","start_seconds":0,"end_seconds":2}。原句和明确人物由程序回填，不再复述。缺少姓名的引句须按上下文补 speaker。跨镜时同一 line_id 重复引用，每段另加 text 填本段逐字原文片段，拼接恰好等于原句。普通台词切到听者独镜时加 voice_kind="offscreen"。
未列入索引的确切原文发声才按 speaker、text、source、起止秒填写。静默镜 dialogue=[]，source_paragraphs 引用触发反应的原段。原文证据优先，禁止新增或复读台词。
"""


def _voice_kind(speaker: str) -> str:
    if re.search(r"内心|心声|心想|独白", speaker):
        return "inner"
    if "旁白" in speaker:
        return "narration"
    if re.search(r"画外音|(?<![A-Za-z])(?:V\.?O\.?|O\.?S\.?)(?![A-Za-z])", speaker, re.I):
        return "offscreen"
    return "onscreen"


def script_lines(script: str, cleanup: dict | None = None) -> list[list[str]]:
    """IDs follow speech_windows, including repeated sentences within one paragraph."""
    evidence, prose = script_evidence(script)
    marks = {}
    non_speech = set()
    for i, kind, speaker in (cleanup or {}).get("marks", []):
        if kind in ("对白", "旁白", "心声"):
            marks.setdefault(i, []).append((kind, speaker))
        elif kind in ("术语", "画面字", "音效"):
            non_speech.add((i, speaker))
    rows = []
    for i, phrases in evidence.items():
        hints = marks.get(i, [])
        speakers = iter(hints)
        for n, phrase in enumerate(phrases, 1):
            if phrase.ambiguous and (i, phrase.text) in non_speech:
                continue
            kind, hint = next(speakers, ("", ""))
            name = speaker_identity(phrase.speaker or "")
            voice = _voice_kind(phrase.speaker or "")
            if voice == "onscreen":
                voice = {"旁白": "narration", "心声": "inner"}.get(kind, voice)
            rows.append([f"{i}.{n}", name or hint, voice, phrase.text])
        if not phrases and i in prose and len(hints) == 1:
            kind, name = hints[0]
            if kind in ("旁白", "心声"):
                rows.append([f"{i}.1", name or kind, _voice_kind(kind), prose[i]])
    return rows


def _text(value) -> str:
    if isinstance(value, str):
        return value.replace("\x00", "").strip()[:2000]
    if isinstance(value, dict):
        # Keep structured prop locations readable without storing model keys as instructions.
        return "，".join(_text(v) for v in value.values() if isinstance(v, str))[:2000]
    return ""


class DirectorBindings:
    """One per episode. Bind speech before model validation and derive silence after retiming."""

    def __init__(self, script, cleanup, people, ids):
        self.lines = {key: (name, voice, text) for key, name, voice, text in script_lines(script, cleanup)}
        self.names = {person["id"]: person["name"] for person in people}
        self.ids = ids

    def name(self, value):
        label = _text(value)
        return self.names.get(self.ids.get(label.casefold(), label), label)

    def direction(self, source, shot, direction):
        raw = source.get("staging")
        data = raw if isinstance(raw, dict) else {}
        cast = [self.names.get(c, c) for c in shot["characters"]]
        visible = data.get("visible_characters")
        if isinstance(visible, list):
            cast = [self.name(c) for c in visible]
        cast = list(dict.fromkeys(filter(None, cast)))
        opening = data.get("opening_characters")
        staging = {
            "visible_characters": cast,
            "opening_characters": list(dict.fromkeys(self.name(c) for c in opening))
            if isinstance(opening, list) else cast,
            "start_state": _text(data.get("start_state")),
            "end_state": _text(data.get("end_state")),
            "move_evidence": _text(data.get("move_evidence")),
        }
        for key in ("positions", "gaze", "props_in", "props_out"):
            entries = data.get(key)
            if isinstance(entries, dict):
                staging[key] = {
                    (self.name(k) if key in ("positions", "gaze") else _text(k)): _text(v)
                    for k, v in entries.items() if _text(k) and _text(v)
                }
        direction["staging"] = staging
        paragraphs = list(direction.get("source_paragraphs") or [])
        for line in direction.get("dialogue") or []:
            key = line.get("line_id")
            if key is not None and not isinstance(key, str):
                # A JSON number would silently collapse 1.10 and 1.1.
                raise ValueError("Script line IDs must be strings")
            key = (key or "").strip()
            original_kind = _voice_kind(str(line.get("speaker") or ""))
            if key:
                if key not in self.lines:
                    raise ValueError("Unknown script line ID")
                speaker, original_kind, text = self.lines[key]
                # A fragment is valid only as a verbatim slice. The ordered
                # review consumes each slice exactly once, including duplicates.
                fragment = line.get("text")
                line["text"] = fragment if isinstance(fragment, str) and fragment and fragment in text else text
                if speaker:
                    line["speaker"] = speaker
                line["line_id"] = key
                paragraph = int(key.split(".")[0])
                if paragraph not in paragraphs:
                    paragraphs.append(paragraph)
            else:
                line.pop("line_id", None)
            if original_kind == "onscreen" and line.get("voice_kind") in ("offscreen", "inner", "narration"):
                original_kind = line["voice_kind"]
            # A voice without visible lips is still part of the native audio.
            # Only an explicit post-production track may suppress the line.
            line["voice_kind"] = original_kind
            line.pop("silent_characters", None)
        direction["source_paragraphs"] = paragraphs

    def silence(self, shot):
        stage = shot["staging"]
        cast = stage["visible_characters"]
        lines = shot.get("dialogue", [])
        speakers = []
        for line in lines:
            name = self.name(speaker_identity(line["speaker"]))
            if line["voice_kind"] == "onscreen" and name not in cast:
                # A listener cutaway need not introduce an extra talking face.
                line["voice_kind"] = "offscreen"
            speakers.append(name if line["voice_kind"] == "onscreen" else None)
        for line, speaker in zip(lines, speakers, strict=True):
            talking = {speaker}
            start, end = line.get("start_seconds"), line.get("end_seconds")
            if start is not None and end is not None:
                for other, name in zip(lines, speakers, strict=True):
                    a, b = other.get("start_seconds"), other.get("end_seconds")
                    if a is not None and b is not None and a < end and start < b:
                        talking.add(name)
            line["silent_characters"] = [c for c in cast if c not in talking]
        stage["silent_characters"] = [c for c in cast if c not in speakers]
