"""Decorate a display copy only. A frozen provider request must never change."""

import hashlib
from pathlib import Path

from fastapi import HTTPException

from server.app.video_catalog import H3_PER_CALL_MODEL, H3_VIDEO_MODEL, LUMEN_H3_STITCH, MUSE_VIDEO_MODEL

from server.app.media_files import (
    MAX_IMAGE_BYTES,
    media_download_url,
    safe_project_media_file,
)


def preview_images(
    project_id: str, directory: Path, assets: list[dict], requests: list[dict]
) -> None:
    by_id = {a["id"]: a for a in assets if isinstance(a, dict) and a.get("id")}
    digests = {}
    for request in requests:
        for image in request.get("images") or []:
            # An unresolved predecessor must stay unillustrated until dispatch.
            asset = by_id.get(image.get("asset_id"))
            digest = image.get("source_sha256") or image.get("sha256")
            if not asset or not digest:
                continue
            for ref in asset.get("reference_images") or []:
                if not isinstance(ref, str) or not ref:
                    continue
                try:
                    path = safe_project_media_file(directory, ref)
                    rel = path.relative_to(directory.resolve())
                    if (
                        rel.parts[:2] != ("assets", "images")
                        or ".hidden" in rel.parts
                        or not path.is_file()
                        or path.stat().st_nlink != 1
                        or path.stat().st_size > MAX_IMAGE_BYTES
                    ):
                        continue
                    if path not in digests:
                        with path.open("rb") as f:
                            digests[path] = hashlib.file_digest(f, "sha256").hexdigest()
                    if digests[path] == digest:
                        image["media_url"] = media_download_url(
                            project_id, rel.as_posix()
                        )
                        suffix = {"face": " · 正脸", "full_body": " · 全身"}.get(
                            image.get("view"), ""
                        )
                        image["label"] = (asset.get("label") or asset["id"]) + suffix
                        break
                except (HTTPException, OSError, RuntimeError, ValueError):
                    continue


def bind_episode_references(units, requests, shots, assets, *, required):
    """Expose planned attachments by unit, and prevent lossy automatic submissions."""
    lookup = {a["id"]: a for a in assets if a.get("id")}
    by_unit = {r["unit_id"]: r for r in requests}
    by_shot = {s["id"]: set(s.get("asset_ids") or []) for s in shots}
    for asset_id, asset in lookup.items():
        for shot_id in asset.get("shot_ids") or []:
            if shot_id in by_shot:
                by_shot[shot_id].add(asset_id)
    for number, unit in enumerate(units, 1):
        request = by_unit.get(unit["id"])
        if not request:
            return f"单元 {number} 缺少请求预览，请重新规划。"
        bound = list(
            dict.fromkeys(
                image["asset_id"]
                for image in request.get("images", [])
                if image.get("asset_id") and image.get("sha256")
            )
        )
        unit["reference_ids"] = bound
        unit["operation"] = request["operation"]
        if not required:
            continue
        needed = set().union(*(by_shot.get(sid, set()) for sid in unit["shots"]))
        # Only the H3 and Muse assemblers may carry optional scenery/props
        # in the prompt instead of attaching an image for each one.
        contextual = {
            aid for aid in request.get("text_reference_ids", [])
            if (request.get("model") in (H3_VIDEO_MODEL, LUMEN_H3_STITCH, MUSE_VIDEO_MODEL) or (
                request.get("model") == H3_PER_CALL_MODEL and 0 < float(request.get("seconds") or 0) <= 15
            ))
            and aid in lookup and lookup[aid].get("kind") in {"scene", "prop"}
            and not lookup[aid].get("required")
            and lookup[aid].get("reference_images")
        }
        invalid = [
            lookup.get(aid, {}).get("label") or aid
            for aid in sorted(needed)
            if (aid not in bound and aid not in contextual)
            or aid not in lookup
            or lookup[aid].get("status") in {"missing", "stale", "deleted"}
        ]
        if invalid:
            return f"单元 {number} 缺少有效参考图（{'、'.join(invalid)}）。请核对资产、接力首帧占用和模型图片上限。"
        if request["operation"] == "text_to_video" or not request.get("images"):
            return f"单元 {number} 未绑定参考图或接力首帧。请先在资产库核对本单元的镜头关联。"
        if request.get("error") == "duplicate_character_reference":
            return f"单元 {number} 的不同角色引用了同一张造型图，请核对角色资产。"
        if request.get("status") == "blocked":
            return f"单元 {number} 的图片或首尾帧无法按要求提交，请检查请求附件。"
    return None
