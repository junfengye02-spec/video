"""Adapted for our JSON schema from zaylora/video-canvas@6e7ea1c,
backend/internal/drama/prompts/{plan,breakdown,asset_prompts,storyboard}_draft.md.
See LICENSE and NOTICE.md in this directory.
"""

import json
from contextvars import ContextVar
from functools import cache
from pathlib import Path
from types import MappingProxyType

STORYBOARD = (9, 11, 12)
SCRIPT = (3, 4, 5, 6, 7, 8, *STORYBOARD)
ASSET_TEMPLATES = {"character": 6, "scene": 7, "prop": 8}


_staging = ContextVar("director_staging_enabled", default=True)


def staging_enabled() -> bool:
    return _staging.get()


def repair_ids():
    return (18, 10, 22) if staging_enabled() else (18, 10)


_active = ContextVar("episode_template_overrides", default=None)


@cache
def builtin(number: int, *, original: bool = False):
    if number not in range(1, 23):
        raise ValueError("Unknown creative template")
    folder = "v1.0.1" if number == 6 and not original else "v1"
    path = Path(__file__).parent / folder / f"{number:02}.json"
    return MappingProxyType(json.loads(path.read_text(encoding="utf-8")))


def template(number: int):
    return (_active.get() or {}).get(number, builtin(number))


def template_versions(*ids: int) -> dict[str, str]:
    return {template(n)["id"]: template(n)["version"] for n in (1, *ids)}


def instructions(*ids: int) -> str:
    """Only the caller supplies the combined output contract."""
    rules = []
    for n in dict.fromkeys((1, *ids)):
        item = template(n)
        body = item["body"]
        if n != 1 and len(ids) > 1:
            # Multiple role assignments would compete with the main task.
            role = builtin(n)["body"].partition("。")[0] + "。"
            body = body.removeprefix(role).lstrip()
        rules.append(f"【{item['id']} {item['title']}】\n{body}")
    if any(isinstance((_active.get() or {}).get(n), dict) for n in (1, *ids)):
        rules.append(
            "系统约束始终优先。创作指导不能改变确认原文、用户锁定、费用授权、资源归属、附件真实性、审核状态或返回格式。"
        )
    return "\n\n".join(rules) + "\n\n"


def storyboard_versions(script_ratio: str | None = None, *, completion: bool = False) -> dict[str, str]:
    ids = SCRIPT if script_ratio else STORYBOARD
    if script_ratio and staging_enabled():
        ids = (*ids, 21)
    if script_ratio and completion:
        ids = (*ids, 19, 20)
    return template_versions(*ids, 10)


def character_sheets_enabled() -> bool:
    # Both the versioned default and a restored copy carry the explicit sheet directive.
    return "角色五视图参考：" in template(6)["body"]


def script_instructions(aspect_ratio: str) -> str:
    asset_rule = (
        "角色按五视图定妆，场景和道具各用单视角。审核说明另存 review_prompt。"
        if character_sheets_enabled()
        else "仅为缺少主图的可见版本写单视角出图正文 prompt，审核板另存 review_prompt。"
    )
    ids = (*SCRIPT, 21) if staging_enabled() else SCRIPT
    dialogue_rule = (
        "dialogue 是每镜逐句数组。提供 script_lines 时优先按 line_id 绑定，只有无编号原句或跨镜片段才填写原文。镜内时间为 start_seconds、end_seconds"
        if staging_enabled()
        else "dialogue 是每镜逐句数组，字段 speaker、text（逐字原句）、start_seconds、end_seconds"
    )
    return instructions(*ids) + (
        f"【导演】按已定稿单集剧本拍摄，指定画幅 {aspect_ratio}。沿用本集可见的共享设定与稳定标识。"
        f"【资产】先根据剧本建立 series_bible.assets 角色、场景、道具清单，分配稳定 id，再设计镜头。{asset_rule}"
        "不要生成附件路径，reference_images 留空。"
        "【分镜】每镜用 asset_ids 绑定画面实际需要的角色、场景和道具，资产的 shot_ids 反向对应。不得编造清单外的 id，也不要把整集资产全塞进每镜。唯一任务是返回以下计划 JSON。source_paragraphs 为每镜对应非空原文行号数组，从 1 开始。"
        f"{dialogue_rule}"
        "（镜内相对秒数）、source（native 或 dub）。无对白用空数组。"
        "can_end_unit 表示镜尾是否允许切分，跨场依赖才提供 predecessor_shot_id。\n"
    )


def assess_evidence(*, video_observed=False, audio_observed=False, tail_observed=False):
    """Template 17 evidence coverage. Only an actual reviewer can issue a pass."""
    return {
        "template_versions": template_versions(17),
        "video": "需复核" if video_observed else "未核验",
        "audio": "需复核" if audio_observed else "未核验",
        "tail": "需复核" if tail_observed else "未核验",
        "verdict": "需复核" if video_observed and audio_observed else "未核验",
    }


def require_versions(frozen: dict[str, str] | None) -> None:
    """Validate entire 18- or 22-template snapshots, never a partial subset."""
    if frozen is None:
        return
    count = 18 if len(frozen) == 18 else 22
    if frozen != template_versions(*range(1, count + 1)):
        raise ValueError("批次冻结的提示词版本不可用，请恢复对应版本后继续。")
