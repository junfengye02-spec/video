import math
import wave
from array import array

import pytest

from server.app.rendering.audio import render_audio_master
from server.app.rendering.models import RenderClip, RenderPlan
from server.app.rendering.unit_audio_seams import unit_audio_seams
from tools.base_tool import resolve_command_path

FFMPEG = resolve_command_path("ffmpeg")
RATE = 48000


def _tone(path, envelope):
    samples = array(
        "h",
        (
            round(12000 * envelope(i / RATE) * math.sin(2 * math.pi * 500 * i / RATE))
            for i in range(int(1.5 * RATE))
        ),
    )
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(RATE)
        output.writeframes(samples.tobytes())


def _plan(tmp_path):
    return RenderPlan(
        project_id="p",
        storyboard_revision="1",
        total_duration_seconds=2,
        output={"width": 720, "height": 1280, "fps": 30},
        render_runtime="ffmpeg",
        audio={"auto_unit_seams": True},
        clips=[
            RenderClip(
                id=str(i),
                shot_id=str(i),
                generation_unit_id=f"u{i}",
                source_path=str(tmp_path / f"{i}.wav"),
                source_duration_seconds=1.5,
                source_has_audio=True,
                source_in_seconds=0,
                source_out_seconds=1,
                timeline_start_seconds=i,
                timeline_duration_seconds=1,
                duration_policy="explicit_trim",
            )
            for i in range(2)
        ],
    )


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg unavailable")
def test_auto_audio_keeps_original_tail_and_next_line_in_place(tmp_path):
    plan = _plan(tmp_path)
    _tone(plan.clips[0].source_path, lambda t: 1 if t < 1.14 or t > 1.4 else 0)
    _tone(
        plan.clips[1].source_path, lambda t: (1 - t / 0.2) if t < 0.2 else int(t >= 0.5)
    )
    original = plan.model_dump()
    output = tmp_path / "master.wav"
    render_audio_master(plan, output)
    assert plan.model_dump() == original
    with wave.open(str(output), "rb") as wav:
        assert wav.getnframes() == 2 * RATE
        samples = array("h", wav.readframes(2 * RATE))[::2]

    def peak(start, end):
        return max(map(abs, samples[int(start * RATE) : int(end * RATE)]))

    assert peak(1.08, 1.13) > 1000
    assert peak(1.15, 1.19) < 10
    assert peak(1.41, 1.49) < 10
    assert peak(1.5, 1.52) > 1000


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg unavailable")
@pytest.mark.parametrize(
    "opening",
    [
        lambda t: 1,
        lambda t: int(t < 0.18),
        lambda t: min(t / 0.03, 1) * max(0, 1 - t / 0.2),
        lambda t: max(0, 1 - t / 0.2) if t < 0.22 else 1,
    ],
)
def test_normal_openings_are_not_delayed(tmp_path, opening):
    plan = _plan(tmp_path)
    _tone(plan.clips[0].source_path, lambda t: int(t < 1.16))
    _tone(plan.clips[1].source_path, opening)
    seam = unit_audio_seams(plan, FFMPEG)[1]
    assert seam.fade_in_start == 0
    assert seam.extension <= 0.02


def test_manual_and_missing_tracks_skip_probes(tmp_path, monkeypatch):
    plan = _plan(tmp_path)
    monkeypatch.setattr(
        "subprocess.run", lambda *a, **kw: pytest.fail("unexpected probe")
    )
    plan.audio.auto_unit_seams = False
    assert not unit_audio_seams(plan, "ffmpeg")
    plan.audio.auto_unit_seams = True
    first = plan.clips[0]
    first.source_has_audio = False
    assert not unit_audio_seams(plan, "ffmpeg")
    first.source_has_audio = True
    first.source_audio.policy = "mix"
    assert not unit_audio_seams(plan, "ffmpeg")
    first.source_audio.policy = "preserve"
    first.source_audio.volume = 0.5
    assert not unit_audio_seams(plan, "ffmpeg")
    first.source_audio.volume = 1
    first.source_in_seconds = 0.2
    first.source_out_seconds = 1.2
    assert not unit_audio_seams(plan, "ffmpeg")
    first.source_in_seconds = 0
    first.source_out_seconds = 1
    first.generation_unit_id = None
    assert not unit_audio_seams(plan, "ffmpeg")


def test_failed_probe_falls_back_to_normal_cut(tmp_path):
    assert not unit_audio_seams(_plan(tmp_path), "/missing/ffmpeg")


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg unavailable")
def test_quiet_incoming_allows_tail_but_not_next_word_in_discarded_audio(tmp_path):
    plan = _plan(tmp_path)
    _tone(plan.clips[0].source_path, lambda t: int(t < 1.1 or t >= 1.24))
    _tone(plan.clips[1].source_path, lambda t: int(t >= 0.4))
    seam = unit_audio_seams(plan, FFMPEG)[1]
    assert 0.10 < seam.extension <= 0.24
    assert seam.fade_in_start == 0


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg unavailable")
def test_no_extension_or_suppression_after_silent_cut(tmp_path):
    plan = _plan(tmp_path)
    _tone(plan.clips[0].source_path, lambda t: int(t < 0.95 or t > 1.05))
    _tone(plan.clips[1].source_path, lambda t: max(0, 1 - t / 0.2))
    assert not unit_audio_seams(plan, FFMPEG)
