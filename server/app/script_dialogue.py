"""Extract speech evidence without converting stage directions into dialogue."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Speech:
    text: str
    speaker: str | None
    ambiguous: bool = False


_QUOTE = re.compile(r'“([^”]+)”|「([^」]+)」|"([^"]+)"|『([^』]+)』')
_VOICE = re.compile(
    r"画外音|内心独白|内心|心声|独白|旁白|V\.?O\.?|O\.?S\.?", re.IGNORECASE
)
_ASIDE = re.compile(r"[（(]([^()（）]*)[）)]")
_CAST = re.compile(
    r"(?:出场|主要|登场)?(?:人物|角色)(?:介绍|简介|设定|及背景|表|小传)?"
)
_LABEL = re.compile(r"^(?:【([^】]+)】|([^：:]+?))\s*[:：]\s*(.+)$")
_METADATA = re.compile(
    r"(?:场景|时间|地点|内景|外景|字幕|片名|标题|镜头|特写|画面|转场|动作|音效|声音|"
    r"背景音|音乐|配乐|环境音|道具|提示|屏幕|提示音|系统提示|短信|SFX|BGM|FX|第\s*\d+\s*集|场\s*\d+)",
    re.IGNORECASE,
)
_VISUAL = re.compile(
    r"(?:写着|写有|印着|印有|刻着|刻有|标着|标有|标注|显示(?:时间|内容|文字)?|字幕|标牌|门牌|牌子|"
    r"短信|发消息|发信息|字样|字迹|代号|绰号|外号|术语|关键词|暗号|名为|称作|叫作|称号|音效|拟声词)[\s：:为的是]*$"
)
_SUFFIX = re.compile(
    r"^(?:一声|两声|几声|字样|几个字|二字|两字|三个字|四字|地响|声响|作响|的声音|的字样|的?(?:字样|标牌|招牌|标签|字迹)|"
    r"[一二三四五六七八九十两几\d]+个[大小]?字|的(?:标准|代号|称号|术语|意思|含义|地方|时候|概念))"
)


def speaker_identity(label: str) -> str:
    """A performance direction or voice channel is not part of a person's name."""
    name = _ASIDE.sub("", label).strip(" 【】")
    marker = _VOICE.search(name)
    if marker and marker.end() == len(name):
        person = name[: marker.start()].strip(" ·-")
        if person:
            return person
        return (
            "旁白"
            if re.fullmatch(r"旁白|画外音|V\.?O\.?", name, re.IGNORECASE)
            else "心声"
        )
    return name


def _is_prop(line, match):
    before = line[: match.start()].rstrip()
    after = line[match.end() :].lstrip()
    if re.search(r"(?:说|问|答|喊|道|心想|念出|说出|喊出)[：:]?$", before):
        return False
    return bool(
        _VISUAL.search(before)
        or _SUFFIX.search(after)
        or (
            before.startswith(("△", "▲", "（特写）"))
            and before.endswith("的")
            and not re.search(r"[。？！!?]", match[0])
        )
    )


def _labelled(label, body):
    name = _ASIDE.sub("", label).strip()
    name = re.sub(r"\s+(?=(?:V\.?O|O\.?S)\.?$)", "", name, flags=re.IGNORECASE)
    if (
        not name
        or _CAST.fullmatch(name)
        or _METADATA.fullmatch(name)
        or _VISUAL.search(name)
    ):
        return None
    if not re.fullmatch(r"[\u3400-\u9fffA-Za-z][\u3400-\u9fffA-Za-z·\d.]{0,8}", name):
        return None
    name = re.sub(r"(?:心里想|心想|暗想)$", "（心声）", name)
    if _QUOTE.match(body):
        name = re.sub(
            r"(?:低声|轻声|大声)?(?:说道|问道|喊道|低声道|开口道|说|问|答|喊)$",
            "",
            name,
        )
        # A narrative lead-in often ends with an action, not a speaker label.
        if (len(speaker_identity(name)) > 4 and not name.isascii()) or re.search(
            r"(笑了?|笑着|点头|摇头|挑眉|回复|诧异|行礼|举手|也|随即|忽然)$", name
        ):
            return None
    if not name or (_QUOTE.match(body) and name in {"他", "她", "我", "他们", "她们"}):
        return None
    marker = _VOICE.search(" ".join(_ASIDE.findall(label)))
    if marker:
        name += f"（{marker[0]}）"
    quote = _QUOTE.fullmatch(body)
    if quote:
        return Speech(quote[quote.lastindex], name)
    if _QUOTE.match(body):
        return None  # quoted speech intertwined with narrative
    return Speech(body, name)


def analyze_script(script: str) -> dict[int, list[Speech]]:
    """Use the same one-based nonempty paragraph numbers as storyboard planning."""
    return script_evidence(script)[0]


def script_evidence(script: str) -> tuple[dict[int, list[Speech]], dict[int, str]]:
    """Return explicit speech or quotes, and unmarked prose that may be narrated."""
    result = {}
    prose = {}
    cast = False
    for line in filter(None, map(str.strip, script.splitlines())):
        index = len(result) + 1
        result[index] = []
        heading = line.strip("【】 ：:")
        if _CAST.fullmatch(heading):
            cast = True
            continue
        if re.match(
            r"^(?:第\s*[一二三四五六七八九十百零〇\d]+\s*集|场\s*\d+\b|\d+-\d+\s|【剧本正文】)",
            line,
        ):
            cast = False
            continue
        voice = re.fullmatch(
            r"[【（(](旁白|内心独白|内心|心声|画外音|VO|OS)[】）)]\s*[:：]?\s*(.+)",
            line,
            re.IGNORECASE,
        )
        labelled = _LABEL.fullmatch(line)
        if voice or labelled:
            label, body = (
                voice.groups()
                if voice
                else ((labelled[1] or labelled[2]).strip(), labelled[3].strip())
            )
            if _CAST.fullmatch(label) or _METADATA.fullmatch(
                _ASIDE.sub("", label).strip()
            ):
                cast = False
                continue
            if speech := _labelled(label, body):
                if not cast:
                    result[index] = [speech]
                continue
        cast = False
        result[index] = [
            Speech(m[m.lastindex], None, True)
            for m in _QUOTE.finditer(line)
            if not _is_prop(line, m)
        ]
        if not _QUOTE.search(line) and not line.startswith(
            ("△", "▲", "【", "（特写）")
        ):
            prose[index] = line
    return result, prose
