"""Image canvases shared by project settings and the quoted generation request."""

from __future__ import annotations

from typing import Literal


ImageRatio = Literal["1:1", "5:4", "4:5", "4:3", "3:4", "3:2", "2:3", "16:9", "9:16", "21:9"]
IMAGE_PRESETS = ("auto", "1K", "2K", "4K")
# Match the gateway's image2CanvasSizes. Send a single exact pixel size so that
# alternative image models and quote-only requests see the same canvas.
IMAGE_CANVASES = {
    "1:1": ("1024x1024", "2048x2048", "2880x2880"),
    "5:4": ("1280x1024", "2240x1792", "3200x2560"),
    "4:5": ("1024x1280", "1792x2240", "2560x3200"),
    "4:3": ("1024x768", "2048x1536", "3200x2400"),
    "3:4": ("768x1024", "1536x2048", "2400x3200"),
    "3:2": ("1536x1024", "2160x1440", "3456x2304"),
    "2:3": ("1024x1536", "1440x2160", "2304x3456"),
    "16:9": ("1280x720", "2560x1440", "3840x2160"),
    "9:16": ("720x1280", "1440x2560", "2160x3840"),
    "21:9": ("1344x576", "2576x1104", "3808x1632"),
}
_PIXEL_TIERS = {
    pixels: tier
    for sizes in IMAGE_CANVASES.values()
    for tier, pixels in enumerate(sizes)
}
IMAGE_SIZES = frozenset(IMAGE_PRESETS) | _PIXEL_TIERS.keys()


def image_canvas(size: str, aspect_ratio: str | None) -> str:
    if size not in IMAGE_SIZES or (aspect_ratio is not None and aspect_ratio not in IMAGE_CANVASES):
        raise ValueError("Unsupported image canvas")
    if size in _PIXEL_TIERS:
        if aspect_ratio is None:
            return size
        tier = _PIXEL_TIERS[size]
    else:
        tier = {"auto": 0, "1K": 0, "2K": 1, "4K": 2}[size]
    return IMAGE_CANVASES[aspect_ratio or "1:1"][tier]


def project_image_canvas(preferences: dict) -> tuple[str, str]:
    size = str(preferences.get("image_size") or "auto").strip()
    ratio = str(preferences.get("aspect_ratio") or "").strip()
    if ratio not in IMAGE_CANVASES:
        ratio = next((r for r, sizes in IMAGE_CANVASES.items() if size in sizes), "16:9")
    return (size if size in IMAGE_SIZES else "auto", ratio)
