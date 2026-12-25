"""Short audio-only overlaps at automatic generation-unit cuts."""

from __future__ import annotations

import math
import subprocess
from array import array
from dataclasses import dataclass

from server.app.rendering.models import RenderClip, RenderPlan

# Inspect at most 400 ms on either side in 20 ms blocks at 8 kHz.
_BLOCK = 0.02
_SAMPLES = 160
_QUIET_DB = -45


@dataclass(frozen=True)
class AudioSeam:
    extension: float
    fade_in_start: float
    fade_duration: float


def _eligible(clip: RenderClip) -> bool:
    return bool(
        clip.generation_unit_id
        and clip.source_has_audio
        and clip.source_audio.policy == "preserve"
        and clip.source_audio.volume == 1
        and clip.source_in_seconds == 0
        and clip.duration_policy != "explicit_retime"
        and clip.timeline_duration_seconds >= 0.5
        and abs(clip.source_out_seconds - clip.timeline_duration_seconds) < 0.001
        and not clip.source_handle_before_seconds
        and not clip.source_handle_after_seconds
        and clip.transition_in.type == clip.transition_out.type == "cut"
    )


def _probe(ffmpeg: str, path: str, start: float) -> array:
    data = subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-nostdin",
            "-ss",
            f"{start:.6f}",
            "-i",
            path,
            "-map",
            "0:a:0",
            "-t",
            "0.4",
            "-ac",
            "1",
            "-ar",
            "8000",
            "-f",
            "s16le",
            "pipe:1",
        ],
        timeout=5,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ).stdout
    return array("h", data)


def _db(samples: array) -> float:
    power = sum(value * value for value in samples) / len(samples)
    return 10 * math.log10(max(power, 1) / 32768**2)


def _levels(samples: array) -> list[float]:
    return [
        _db(samples[i : i + _SAMPLES])
        for i in range(0, len(samples) - _SAMPLES + 1, _SAMPLES)
    ]


def _opening_delay(samples: array, levels: list[float]) -> float:
    # Only suppress a burst already loud in the first 5 ms, decaying rapidly
    # into a long quiet gap. Preserve attacks, sustained words and close replies.
    if _db(samples[:40]) < -24 or levels[0] < max(levels[:10]) - 3:
        return 0
    for end in range(4, 12):
        if (
            levels[end - 1] >= _QUIET_DB
            and max(levels[end : end + 8]) < _QUIET_DB
            and levels[end - 2] < levels[0] - 10
        ):
            return (end + 5) * _BLOCK
    return 0


def _seam(ffmpeg: str, previous: RenderClip, current: RenderClip) -> AudioSeam | None:
    cut = previous.timeline_duration_seconds
    tail = _levels(_probe(ffmpeg, previous.source_path, cut - 2 * _BLOCK))
    if len(tail) < 5 or min(tail[1:3]) < -38:
        return None

    # Keep the sound crossing the cut, but never bring in a new onset after
    # silence or run past actual decoded audio.
    extension = min(
        previous.source_duration_seconds - cut, (len(tail) - 2) * _BLOCK, 0.36
    )
    tail_decayed = False
    for i in range(3, len(tail) - 2):
        if max(tail[i : i + 3]) < _QUIET_DB:
            tail_decayed = True
            onset = next(
                (j for j in range(i + 3, len(tail)) if tail[j] >= _QUIET_DB), len(tail)
            )
            extension = min(extension, (onset - 2) * _BLOCK)
            break

    head = _probe(ffmpeg, current.source_path, 0)
    levels = _levels(head)
    if len(levels) < 19:
        return None
    delay = 0
    if tail_decayed and min(tail[1:3]) >= -24 and abs(tail[2] - levels[0]) < 6:
        delay = _opening_delay(head, levels)
    if delay and delay + 0.06 <= extension + 1e-6:
        return AudioSeam(extension, delay, 0.06)

    # For a normal reply, finish the overlap by the first audible block.
    onset = next((i for i, db in enumerate(levels) if db >= _QUIET_DB), len(levels))
    extension = min(extension, max(_BLOCK, onset * _BLOCK))
    return AudioSeam(extension, 0, min(0.02, extension))


def unit_audio_seams(plan: RenderPlan, ffmpeg: str) -> dict[int, AudioSeam]:
    """Index by incoming clip. No change to video, timeline or source offsets."""
    audio = plan.audio
    if not audio.auto_unit_seams or any(
        (audio.music, audio.dialogue, audio.narration, audio.sfx, audio.ambience)
    ):
        return {}
    seams = {}
    for index, current in enumerate(plan.clips[1:], 1):
        previous = plan.clips[index - 1]
        if (
            not _eligible(previous)
            or not _eligible(current)
            or previous.source_duration_seconds - previous.source_out_seconds < 0.06
            or abs(
                previous.timeline_start_seconds
                + previous.timeline_duration_seconds
                - current.timeline_start_seconds
            )
            > 0.001
        ):
            continue
        try:
            seam = _seam(ffmpeg, previous, current)
        except (OSError, subprocess.SubprocessError, ValueError):
            continue
        if seam:
            seams[index] = seam
    return seams
