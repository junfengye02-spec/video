"""Ordered image references for the variable-duration MiniMax H3 endpoint."""

from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps


def select_h3_references(
    ids: list[str],
    assets: dict[str, dict[str, Any]],
    *,
    has_start: bool,
    limit: int | None,
    resolve: Callable[[str], Path | None],
    preferred_images: int = 3,
    prefer_props: bool = False,
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """One sheet per look, then optional context. Never drop a required asset.

    Three is a preference for a two-person shot, not a provider limit. If the
    cast plus required assets exceed the hard limit the normal request check
    will block the unit rather than silently removing a character.
    """
    slots = min(preferred_images, limit if limit is not None else 9) - int(has_start)
    selected = []
    optional = []
    lookup = dict(assets)
    for aid in ids:
        asset = assets.get(aid)
        if not asset:
            continue
        actor = asset.get("kind") == "character"
        refs = asset.get("reference_images") or []
        first = next((path for path in refs if resolve(path) is not None), None)
        if first:
            lookup[aid] = {**asset, "reference_images": [first]}
        if actor or asset.get("required") or (refs and not first):
            selected.append(aid)
        elif first:
            optional.append(aid)

    selected.sort(key=lambda aid: assets[aid].get("kind") != "character")
    # A carried frame already provides the scene. Keep individual props
    # (e.g. different pendants worn by the cast) when the short template fills.
    preferred = "prop" if prefer_props else "scene"
    optional.sort(key=lambda aid: assets[aid].get("kind") != preferred)
    available = slots - sum(bool(assets[aid].get("reference_images")) for aid in selected)
    if available > 0:
        selected.extend(optional[:available])
    return selected, lookup


def h3_image(data: bytes, mime: str, role: str) -> tuple[bytes, str]:
    """Send a complete sheet without cropping. Start frames bypass this function."""
    try:
        with Image.open(BytesIO(data)) as source:
            if max(source.size) > 8192 or source.width * source.height > 32_000_000:
                return data, mime
            image = ImageOps.exif_transpose(source)
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                image = Image.new("RGB", image.size, "white")
                image.paste(rgba, mask=rgba.getchannel("A"))
            image.thumbnail((1536, 1536), Image.Resampling.LANCZOS)
            buffer = BytesIO()
            image.convert("RGB").save(buffer, "JPEG", quality=93 if role == "character" else 90)
            return buffer.getvalue(), "image/jpeg"
    except (OSError, ValueError, Image.DecompressionBombError):
        # Preserve legacy references in formats that Pillow cannot decode.
        return data, mime
