"""Character references derived only from a new, uncommitted director proposal."""

import re
from collections import defaultdict

SHEET_PREFIX = "角色五视图参考："
SHEET_RULE = (
    SHEET_PREFIX + "一张横版画布只呈现同一人、同一套服装的五个视角。"
    "左侧 2/3 横向三等宽并排正面、侧面、背面三视图，均为从头到鞋的自然站姿全身像，手脚清楚。"
    "右侧 1/3 上下等高两张面部特写，上方正面大特写，下方四十五度侧前方脸部特写。完整呈现发际线到下巴，无遮挡，自然中性表情，面部清晰。"
    "脸型、五官比例、年龄、身材、发型、服装材质颜色及配饰完全一致。"
    "纯净浅灰背景，柔和均匀照明，无文字、边框、标尺、水印或旁人。"
)


def is_character_sheet(prompt: str) -> bool:
    return prompt.lstrip().startswith(SHEET_PREFIX)


_GENERIC = {
    "",
    "main",
    "default",
    "base",
    "primary",
    "主图",
    "主造型",
    "默认造型",
    "造型",
    "定妆照",
    "定妆主图",
    "可见造型",
    "本集造型",
    "常规造型",
    "基础造型",
    "初始造型",
    "默认",
    "常服",
}
_PLACEHOLDER = re.compile(
    r"待(?:提供|定|补|确认|完善)|未(?:提供|知|定|明确|描述|指定)|暂无|不详|placeholder|\bTBD\b",
    re.IGNORECASE,
)
_LAYOUT = re.compile(
    r"定妆主图|单人正面|单视角|五视图|三视图|拼板|多视图|单张全身|干净背景|无文字|无水印|无第二人|single full-body view|clean background|turnaround",
    re.IGNORECASE,
)
_CLOTHING = re.compile(
    r"服装|套装|衣|裙|裤|鞋|外套|衬衫|夹克|西装|婚服|礼服|旗袍|大褂|长袍|衬衣|短袖|礼裙|卫衣|T恤|shirt|coat|suit|dress",
    re.IGNORECASE,
)


_ACCESSORY = re.compile(
    r"帽|项链|胸针|领带|发带|发簪|发卡|头纱|鞋跟|首饰|耳坠|手镯|耳环|腰带|眼镜|围巾|手套|饰品|别针|珠宝|配饰"
)
_APPEARANCE = re.compile(
    r"发色|发型|短发|长发|卷发|直发|黑发|红发|脸|五官|眉|眼睛|鼻|嘴|体型|年龄|hair|eyes|face",
    re.IGNORECASE,
)


def _parts(value):
    return [
        s.strip()
        for s in re.split(r"[，,。；;\n]+", value or "")
        if s.strip() and not (_PLACEHOLDER.search(s) or _LAYOUT.search(s))
    ]


def _key(label):
    return label.strip("（）()【】[] ·_-—").casefold()


def resolve_characters(bible):
    """Resolve only unique name/alias and explicit identity links, before inferring assets."""
    people = {p["id"]: p for p in bible["characters"]}
    names = defaultdict(set)
    for cid, person in people.items():
        for key in (cid, person["name"], *person.get("aliases", [])):
            names[key.casefold()].add(cid)
    refs = {key: next(iter(ids)) for key, ids in names.items() if len(ids) == 1}
    person_names = set(names)
    looks = {}
    remap = {}
    kept = []
    for asset in bible["assets"]:
        if asset["kind"] != "character":
            kept.append(asset)
            continue
        label = asset["label"]
        cid = asset.get("character_id")
        if cid not in people:
            cid = refs.get(label.casefold())
        if not cid:
            candidates = {
                owner
                for key, owner in refs.items()
                if label.casefold().startswith(key)
                and (
                    _key(label[len(key) :]) in _GENERIC
                    or label[len(key) :].startswith(("（", "(", "-", "·", "_", "【"))
                )
            }
            if len(candidates) == 1:
                cid = candidates.pop()
        if not cid:
            candidates = {
                c
                for c in people
                if asset["id"] in (c, f"character-{c}")
                or asset["id"].startswith((c + "_", "character-" + c + "_"))
            }
            if len(candidates) == 1:
                cid = candidates.pop()
        if not cid:
            candidates = {
                refs[a.casefold()]
                for a in asset.get("aliases", [])
                if a.casefold() in refs
            }
            if len(candidates) == 1:
                cid = candidates.pop()
        if cid not in people:
            kept.append(asset)
            continue
        person = people[cid]
        keys = sorted(
            (person["name"], cid, *person.get("aliases", [])), key=len, reverse=True
        )
        suffix = next(
            (
                _key(label[len(k) :])
                for k in keys
                if label.casefold().startswith(k.casefold())
            ),
            _key(label),
        )
        variant = asset.get("look_id") or suffix
        if not asset.get("look_id") and variant in _GENERIC:
            variant = ""
            if (
                asset["id"].startswith(cid + "_")
                and _key(asset["id"][len(cid) + 1 :]) not in _GENERIC
            ):
                variant = asset["id"][len(cid) + 1 :]
        asset["character_id"] = cid
        if variant:
            asset["look_id"] = variant
        else:
            asset.pop("look_id", None)
            asset["label"] = person["name"]
        primary = looks.setdefault((cid, variant), asset)
        if primary is asset:
            kept.append(asset)
        else:
            remap[asset["id"]] = primary["id"]
            primary["shot_ids"] = list(
                dict.fromkeys(primary["shot_ids"] + asset["shot_ids"])
            )
        aliases = [
            *primary.get("aliases", []),
            label,
            *asset.get("aliases", []),
            *person.get("aliases", []),
        ]
        primary["aliases"] = list(
            dict.fromkeys(a for a in aliases if a and a != primary["label"])
        )
        for alias in (asset["id"], label, *asset.get("aliases", [])):
            names[alias.casefold()].add(cid)
    bible["assets"] = kept
    refs = {key: next(iter(ids)) for key, ids in names.items() if len(ids) == 1}
    # Resolve only unambiguous look names. Person names must not override a
    # shot's reverse link to a particular costume, or shadow a real asset id.
    targets = defaultdict(set)
    asset_ids = {a["id"] for a in kept}
    for asset in looks.values():
        aid = asset["id"]
        remap[aid] = aid
        for alias in (asset["label"], asset.get("look_id"), *asset["aliases"]):
            if alias and alias.casefold() not in person_names and alias not in asset_ids:
                targets[alias].add(aid)
    for alias, ids in targets.items():
        if len(ids) == 1:
            remap.setdefault(alias, next(iter(ids)))
    refs.update({cid.casefold(): cid for cid in people})
    return refs, remap


def bind_looks(bible, shots):
    """Explicit shot selection outranks reverse links, then the unique default."""
    groups = defaultdict(list)
    for asset in bible["assets"]:
        if asset.get("kind") == "character" and asset.get("character_id"):
            groups[asset["character_id"]].append(asset)
    for cid, assets in groups.items():
        links = {a["id"]: [] for a in assets}
        default = next(
            (a for a in assets if not a.get("look_id")),
            assets[0] if len(assets) == 1 else None,
        )
        previous = {}
        for shot in shots:
            scene = shot.get("scene_id")
            selected = [a for a in assets if a["id"] in shot["asset_ids"]]
            if not selected:
                selected = [a for a in assets if shot["id"] in a["shot_ids"]]
            if not selected and cid not in shot["characters"]:
                continue
            # Preserve genuinely conflicting links for the planner's preflight.
            # An incidental generic reference may accompany one precise costume.
            named = [a for a in selected if a.get("look_id")]
            if len(named) > 1:
                for asset in named:
                    links[asset["id"]].append(shot["id"])
                previous.pop(scene, None)
                continue
            choice = next(iter(named or selected), previous.get(scene, default))
            if not choice:
                continue
            if scene:
                previous[scene] = choice
            shot["asset_ids"] = [
                aid
                for aid in shot["asset_ids"]
                if aid not in links or aid == choice["id"]
            ]
            links[choice["id"]].append(shot["id"])
        for asset in assets:
            asset["shot_ids"] = links[asset["id"]]


def apply_character_sheets(bible):
    """Keep reference composition out of visual_lock, which is also sent to video."""
    people = {c["id"]: c for c in bible["characters"]}
    grouped = defaultdict(list)
    for asset in bible["assets"]:
        if asset["kind"] == "character":
            grouped[asset.get("character_id")].append(asset)
    for cid, assets in grouped.items():
        person = people.get(cid)
        lock = person.get("visual_lock", "") if person else ""
        parts = _parts(lock)
        wardrobe = [s for s in parts if _CLOTHING.search(s) or _ACCESSORY.search(s)]
        identity = [s for s in parts if s not in wardrobe]
        if _PLACEHOLDER.search(lock) and not any(
            _APPEARANCE.search(s) for s in identity
        ):
            identity.append("自然眉形，鼻梁轮廓清晰，发际线与五官间距固定")
        if person:
            if len(assets) > 1 or any(a.get("look_id") for a in assets):
                person["visual_lock"] = "，".join(identity) or person["name"]
            elif _LAYOUT.search(lock) or _PLACEHOLDER.search(lock):
                person["visual_lock"] = "，".join(identity + wardrobe) or person["name"]
        for asset in assets:
            original = _parts(asset["prompt"].removeprefix(SHEET_RULE))
            # Preserve the whole look, including unconventional accessories.
            # Only discard a conflicting identity clause or a second default outfit.
            variant = asset.get("look_id")
            details = list(identity)
            if not variant:
                details.extend(wardrobe)
            for part in original:
                if (
                    _APPEARANCE.search(part)
                    and not _CLOTHING.search(part)
                    and any(_APPEARANCE.search(s) for s in identity)
                    and not _ACCESSORY.search(part)
                ):
                    continue
                if (
                    not variant
                    and wardrobe
                    and _CLOTHING.search(part)
                    and not _ACCESSORY.search(part)
                ):
                    continue
                details.append(part)
            description = "，".join(dict.fromkeys([asset["label"], *details]))
            asset["prompt"] = SHEET_RULE + "\n" + description
