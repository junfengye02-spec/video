"""Video planning defaults and the Yven /api/pricing catalog, 2026-12-24.

The NewAPI video token still determines which model IDs are offered. These
contracts supply per-call planning defaults only. Live quotes and receipts
remain authoritative for prices and charges.
"""

from typing import TypedDict

H3_VIDEO_MODEL = "MiniMax H3"
H3_PER_CALL_MODEL = "MiniMax H3 30s 按次"
LUMEN_H3_STITCH = "lumen-h3-30s-stitch"
H3_SHORT_REFERENCE_LIMIT = 7
MUSE_VIDEO_MODEL = "muse-video-2.0"
DEFAULT_VIDEO_MODEL = MUSE_VIDEO_MODEL


class VideoContract(TypedDict):
    video_default_seconds: int
    video_durations: list[int]
    video_modes: list[str]
    video_image_limit: int | None
    video_aspect_ratios: list[str]


# Keep names verbatim. The two 768p H3 variants encode their duration in the
# model name and use the documented fixed-duration transport contract.
VIDEO_CATALOG: dict[str, VideoContract] = {
    "Dreamina Seedance 2.0": {
        "video_default_seconds": 4,
        "video_durations": list(range(4, 16)),
        "video_modes": [
            "first-last-frame",
            "image-to-video",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 9,
        "video_aspect_ratios": ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
    },
    "Dreamina Seedance 2.0 Fast": {
        "video_default_seconds": 4,
        "video_durations": list(range(4, 16)),
        "video_modes": [
            "first-last-frame",
            "image-to-video",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 9,
        "video_aspect_ratios": ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
    },
    "Dreamina Seedance 2.0 Mini": {
        "video_default_seconds": 4,
        "video_durations": list(range(4, 16)),
        "video_modes": [
            "first-last-frame",
            "image-to-video",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 9,
        "video_aspect_ratios": ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
    },
    "Dreamina Seedance 2.5": {
        "video_default_seconds": 4,
        "video_durations": list(range(4, 31)),
        "video_modes": [
            "first-last-frame",
            "image-to-video",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 30,
        "video_aspect_ratios": ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
    },
    "Dreamina Seedance 2.5 Flash": {
        "video_default_seconds": 4,
        "video_durations": list(range(4, 31)),
        "video_modes": [
            "first-last-frame",
            "image-to-video",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 30,
        "video_aspect_ratios": ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
    },
    "Dreamina Seedance 2.6": {
        "video_default_seconds": 5,
        "video_durations": list(range(4, 31)),
        "video_modes": [
            "first-last-frame",
            "image-to-video",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 30,
        "video_aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],
    },
    "Dreamina Seedance 2.6 flash": {
        "video_default_seconds": 5,
        "video_durations": list(range(4, 31)),
        "video_modes": [
            "first-last-frame",
            "image-to-video",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 10,
        "video_aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],
    },
    "HappyWan official": {
        "video_default_seconds": 5,
        "video_durations": list(range(4, 46)),
        "video_modes": ["image-to-video", "text-to-video"],
        "video_image_limit": 50,
        "video_aspect_ratios": ["16:9", "21:9", "4:3", "1:1", "3:4", "9:16"],
    },
    H3_VIDEO_MODEL: {
        "video_default_seconds": 4,
        "video_durations": list(range(4, 16)),
        "video_modes": ["image-to-video", "reference-video", "text-to-video"],
        "video_image_limit": 9,
        "video_aspect_ratios": ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"],
    },
    # Local 15s request policy for this gateway alias. Always send the duration
    # explicitly, even though the project has only one duration to choose from.
    LUMEN_H3_STITCH: {
        "video_default_seconds": 15,
        "video_durations": [15],
        "video_modes": ["image-to-video", "reference-video", "text-to-video"],
        "video_image_limit": 9,
        "video_aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4"],
    },
    H3_PER_CALL_MODEL: {
        "video_default_seconds": 15,
        "video_durations": [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 20, 30],
        "video_modes": ["image-to-video", "reference-video", "text-to-video"],
        "video_image_limit": 9,
        "video_aspect_ratios": ["16:9", "9:16"],
    },
    "Minimax-H3-768p-933-10s": {
        "video_default_seconds": 10,
        "video_durations": [10],
        "video_modes": [
            "image-to-video",
            "reference-audio",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 9,
        "video_aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9", "3:2", "2:3"],
    },
    "Minimax-H3-768p-933-15s": {
        "video_default_seconds": 15,
        "video_durations": [15],
        "video_modes": [
            "image-to-video",
            "reference-audio",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 9,
        "video_aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9", "3:2", "2:3"],
    },
    # Meta supports more media and longer clips directly. The gateway for this
    # exact ID caps total attachments at 10. Retain the studio's 4–15s policy.
    MUSE_VIDEO_MODEL: {
        "video_default_seconds": 4,
        "video_durations": list(range(4, 16)),
        "video_modes": ["image-to-video", "text-to-video"],
        "video_image_limit": 10,
        "video_aspect_ratios": ["16:9", "9:16", "4:3", "3:4", "1:1", "21:9"],
    },
    "Muse 2 Video": {
        "video_default_seconds": 5,
        "video_durations": list(range(4, 61)),
        "video_modes": [
            "first-last-frame",
            "image-to-video",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 20,
        "video_aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3"],
    },
    "Seedance 2.0 Fast 按次": {
        "video_default_seconds": 4,
        "video_durations": list(range(4, 16)),
        "video_modes": ["image-to-video", "text-to-video"],
        "video_image_limit": 9,
        "video_aspect_ratios": ["16:9", "9:16", "4:3", "3:4", "1:1", "21:9", "3:2", "2:3"],
    },
    "Seedance 2.0 · 官转": {
        "video_default_seconds": 4,
        "video_durations": list(range(4, 16)),
        "video_modes": ["image-to-video", "reference-audio", "text-to-video"],
        "video_image_limit": 9,
        "video_aspect_ratios": ["16:9", "9:16", "1:1", "4:3"],
    },
    "Seedance 2.0 全参 按次": {
        "video_default_seconds": 4,
        "video_durations": list(range(4, 16)),
        "video_modes": ["image-to-video", "reference-video", "text-to-video"],
        "video_image_limit": 9,
        "video_aspect_ratios": ["16:9", "9:16", "4:3", "3:4", "1:1", "21:9"],
    },
    "Seedance 2.5 Pro·原生过脸（按秒）": {
        "video_default_seconds": 5,
        "video_durations": list(range(5, 31)),
        "video_modes": ["image-to-video", "reference-video", "text-to-video"],
        "video_image_limit": 30,
        "video_aspect_ratios": ["16:9", "9:16", "1:1"],
    },
    "Seedance 2.5 ·原生过脸": {
        "video_default_seconds": 5,
        "video_durations": list(range(5, 31)),
        "video_modes": ["image-to-video", "reference-video", "text-to-video"],
        "video_image_limit": 30,
        "video_aspect_ratios": ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"],
    },
    "Seedance 2.6": {
        "video_default_seconds": 5,
        "video_durations": list(range(4, 31)),
        "video_modes": [
            "first-last-frame",
            "image-to-video",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 30,
        "video_aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],
    },
    "Seedance 2.6 flash 按次": {
        "video_default_seconds": 5,
        "video_durations": list(range(4, 31)),
        "video_modes": ["image-to-video", "reference-video", "text-to-video"],
        "video_image_limit": 10,
        "video_aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],
    },
    "Seedance 2.6 按次": {
        "video_default_seconds": 5,
        "video_durations": list(range(4, 31)),
        "video_modes": ["image-to-video", "reference-video", "text-to-video"],
        "video_image_limit": 30,
        "video_aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],
    },
    "wan3.0": {
        "video_default_seconds": 4,
        "video_durations": list(range(2, 31)),
        "video_modes": [
            "first-last-frame",
            "image-to-video",
            "reference-audio",
            "reference-video",
            "text-to-video",
        ],
        "video_image_limit": 10,
        "video_aspect_ratios": [
            "auto",
            "adaptive",
            "21:9",
            "16:9",
            "4:3",
            "1:1",
            "3:4",
            "9:16",
        ],
    },
}
