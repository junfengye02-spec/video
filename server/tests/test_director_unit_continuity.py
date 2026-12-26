"""Offline checks for director boundaries, request packing and adopted frames."""

import hashlib
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from server.app.generation_units.continuity import should_inherit_tail
from server.app.openmontage_runner import VideoModelInputError, _unit_request_inputs
from server.app.generation_units.prompt import PROMPT_CONTRACT_VERSION
from server.app.projects.request_images import bind_episode_references
from server.app.tasks.generation_unit_videos import (
    _apply_previous_unit_tail,
    _load_and_validate_snapshot,
)
from server.app.tasks.service import GENERATION_UNIT_VIDEO_TASK_TYPE
from server.app.tasks.worker import PermanentTaskError, TaskWaitingDependency
from server.app.video_catalog import (
    H3_PER_CALL_MODEL,
    H3_VIDEO_MODEL,
    LUMEN_H3_STITCH,
    MUSE_VIDEO_MODEL,
)
from server.app.video_model_profiles import build_generation_plan, video_model_profile


def _shot(index, seconds=5, **fields):
    return {
        "id": f"s{index}",
        "scene_id": "hall",
        "episode_number": 1,
        "index": index,
        "prompt": "来客在门口停下。",
        "recommended_duration_seconds": seconds,
        "duration_range_seconds": [seconds, seconds],
        "can_merge_with_next": True,
        "continuity": {"mode": "cut", "inherit_previous_tail": False},
        **fields,
    }


def _plan(shots, model=MUSE_VIDEO_MODEL, **kwargs):
    return build_generation_plan(
        storyboard={"shots": shots, "duration_policy": "director"},
        model_id=model,
        **kwargs,
    )


def test_round_boundary_breaks_ties_but_cannot_force_padding_or_ignore_locked_cuts():
    shots = [_shot(i, round_id=r) for i, r in enumerate(["a", "a", "b", "b"], 1)]
    plan = _plan(shots)
    assert [u.shot_ids for u in plan.generation_units] == [["s1", "s2"], ["s3", "s4"]]
    assert "戏剧回合" in plan.generation_units[0].group_reason
    shots[1]["can_end_unit"] = False
    plan = _plan(shots)
    assert plan.can_generate and plan.generation_unit_count == 2
    assert plan.generation_units[0].shot_ids[-1] != "s2"

    small = [_shot(1, 2, round_id="a"), _shot(2, 2, round_id="b")]
    for model, request in ((MUSE_VIDEO_MODEL, 4), (LUMEN_H3_STITCH, 16)):
        plan = _plan(small, model)
        assert plan.generation_unit_count == 1
        assert plan.native_total_duration_seconds == request
        assert plan.timeline_total_duration_seconds == 4


def test_equally_economical_cuts_prefer_natural_pacing_only_on_directed_rounds():
    shots = [_shot(i, round_id="dialogue") for i in range(1, 5)]
    assert [u.timeline_duration_seconds for u in _plan(shots).generation_units] == [10, 10]
    for shot in shots:
        shot["dialogue"] = [{"line_id": str(shot["index"]), "text": "请进。"}]
    assert [u.timeline_duration_seconds for u in _plan(shots).generation_units] == [10, 10]
    assert _plan(shots[:3]).generation_unit_count == 1
    for shot in shots:
        del shot["round_id"]
    assert [u.timeline_duration_seconds for u in _plan(shots).generation_units] == [15, 5]


def test_reverse_keeps_serial_dependency_and_state_but_not_an_inherited_frame():
    opening = _shot(1, 12, staging={"start_state": "门关着", "end_state": "门开了一条缝"})
    reverse = _shot(2, continuity={
        "mode": "carry", "inherit_previous_tail": True, "boundary": "cut_or_reverse",
        "first_frame": {"source": "inherited", "status": "ready", "asset_id": "old"},
    })
    plan = _plan([opening, reverse])
    first, second = plan.generation_units
    assert plan.can_generate and second.predecessor_unit_id == first.id
    assert second.operation == "text_to_video" and not should_inherit_tail(second, reverse)
    assert "独立构图" in second.group_reason
    assert plan.generation_segments[0].start_state == "门关着"
    assert plan.generation_segments[1] == second.prompt_segments[0]
    assert second.prompt_segments[0].start_state == first.prompt_segments[0].end_state == "门开了一条缝"
    assert second.prompt_segments[0].transition == "cut"

    reverse["staging"] = {"start_state": "从门内看去"}
    assert _plan([opening, reverse]).generation_segments[1].start_state == "从门内看去"
    assert _plan([_shot(1), reverse]).generation_unit_count == 1
    reverse["continuity"] = {"boundary": "scene_first_shot"}
    del reverse["staging"]
    assert _plan([opening, reverse]).generation_segments[1].start_state != "门开了一条缝"


def test_legacy_cuts_and_continuations_of_a_split_reverse_use_real_tail():
    shot = _shot(2)
    first, second = _plan([_shot(1, 12), shot]).generation_units
    assert second.predecessor_unit_id == first.id
    assert second.operation == "image_to_video" and should_inherit_tail(second, shot)
    shot["continuity"]["boundary"] = "cut_or_reverse"
    frozen = second.model_dump()
    assert not should_inherit_tail(frozen, shot)
    frozen["prompt_segments"][0]["segment_index"] = 2
    assert should_inherit_tail(frozen, shot)


def _profile(model, operation, provider):
    profile = video_model_profile(model, operation, provider=provider)
    if model != H3_PER_CALL_MODEL:
        return profile
    return profile.model_copy(update={
        "verification_status": "verified", "supports_start_frame": True,
        "duration_mode": "fixed", "fixed_duration_seconds": 15,
        "supported_duration_seconds": [],
    })


@pytest.mark.parametrize("model,limit", [
    (MUSE_VIDEO_MODEL, 10), (H3_VIDEO_MODEL, 9), (LUMEN_H3_STITCH, 9), (H3_PER_CALL_MODEL, 7),
])
def test_attachment_budget_includes_reverse_links_and_only_the_actual_opening(model, limit):
    shots = [
        _shot(1, can_merge_with_next=False),
        _shot(2, asset_ids=["a", "b", "c"]),
        _shot(3, asset_ids=[f"b{i}" for i in range(limit - 4)]),
    ]
    bible = {"assets": [{"id": "linked", "kind": "character", "shot_ids": ["s3"]}]}

    def count():
        plan = _plan(shots, model, series_bible=bible, profile_resolver=_profile)
        assert plan.can_generate, plan.issues
        return plan.generation_unit_count

    assert count() == 3
    shots[1]["continuity"]["boundary"] = "cut_or_reverse"
    assert count() == 2
    shots[1]["continuity"]["explicit_user_first_frame_asset_id"] = "composition"
    assert count() == 3
    shots[1]["continuity"]["explicit_user_first_frame_asset_id"] = "a"
    assert count() == 2


def test_short_h3_image_limit_must_not_hide_a_legal_20_second_group():
    shots = [_shot(1, 10, asset_ids=[f"c{i}" for i in range(8)]), _shot(2, 10)]
    plan = _plan(shots, H3_PER_CALL_MODEL)
    assert plan.can_generate, plan.issues
    assert plan.generation_unit_count == 1 and plan.native_total_duration_seconds == 20


def test_reverse_waits_for_adoption_and_rejects_a_renamed_tail_before_encoding(tmp_path):
    previous = SimpleNamespace(
        diagnostics_json={}, status="running", active=True, output_path="prior.mp4",
        timeline_duration_seconds=5,
    )
    (tmp_path / previous.output_path).write_bytes(b"adopted video stub")
    shot = _shot(2, continuity={"boundary": "cut_or_reverse"}, asset_ids=["scene"])

    def bind(inherit=False):
        return _apply_previous_unit_tail(
            context=SimpleNamespace(project_id="project"),
            dependency={
                "previous_generation_unit_id": "prior",
                "previous_generation_unit_revision": 1,
                "inherit_previous_tail": inherit,
            },
            source_shots=[shot],
            series_bible={},
            session_factory=lambda: nullcontext(SimpleNamespace(get=lambda cls, key: previous)),
            media_store=SimpleNamespace(project_dir=lambda key: tmp_path),
        )

    with pytest.raises(TaskWaitingDependency):
        bind()
    previous.status = "complete"
    assert bind() is None
    with pytest.raises(TaskWaitingDependency):
        bind(inherit=True)

    tail = b"exact copy of the adopted tail"
    digest = hashlib.sha256(tail).hexdigest()
    previous.diagnostics_json = {"tail_frame": {"frame_sha256": digest}}
    (tmp_path / "renamed.png").write_bytes(tail)
    unit = _plan([_shot(1, 12), shot]).generation_units[1].model_dump()
    unit["forbidden_tail_sha256"] = bind()
    assert unit["forbidden_tail_sha256"] == digest
    previous.diagnostics_json = {"tail_frame": {"path": "renamed.png"}}
    assert bind() == digest
    args = dict(
        project_dir=tmp_path,
        generation_unit=unit,
        source_shots=[shot],
        compiled_prompt="从屋内望向门外。",
        series_bible={"assets": [{
            "id": "scene", "kind": "scene", "reference_images": ["renamed.png"],
        }]},
        project_aspect_ratio="9:16",
    )
    with pytest.raises(VideoModelInputError) as error:
        _unit_request_inputs(**args)
    assert error.value.code == "independent_opening_uses_previous_tail"
    (tmp_path / "renamed.png").write_bytes(b"different composition")
    _, summary = _unit_request_inputs(**args)
    assert summary["status"] == "waiting_dependency"
    assert [image["asset_id"] for image in summary["images"]] == ["scene"]


@pytest.mark.parametrize("model", [MUSE_VIDEO_MODEL, H3_VIDEO_MODEL, LUMEN_H3_STITCH])
def test_locked_action_can_use_text_for_optional_context_but_never_for_cast(tmp_path, model):
    # A stunt with four actors and several props cannot be cut mid-swing.
    cap = 10 if model == MUSE_VIDEO_MODEL else 9
    cast = [f"actor-{i}" for i in range(4)]
    refs = cast + [f"prop-{i}" for i in range(cap - 5)] + ["room"]
    shots = [
        _shot(1, can_merge_with_next=False),
        _shot(2, 1, asset_ids=refs[:-1], can_end_unit=False),
        _shot(3, 1, asset_ids=["actor-0", "room"], can_end_unit=False),
        _shot(4, 2, asset_ids=["actor-0"]),
    ]
    assets = []
    for aid in refs:
        path = tmp_path / f"{aid}.png"
        path.write_bytes(aid.encode())
        assets.append({
            "id": aid, "kind": "character" if aid in cast else "scene" if aid == "room" else "prop",
            "required": aid != "room", "reference_images": [path.name], "status": "ready",
        })
    bible = {"assets": assets}
    plan = _plan(shots, model, series_bible=bible)
    assert plan.can_generate and plan.generation_unit_count == 2
    u = plan.generation_units[-1]
    assert u.shot_ids == ["s2", "s3", "s4"]
    _, request = _unit_request_inputs(
        project_dir=tmp_path, generation_unit=u.model_dump(), source_shots=shots[1:],
        compiled_prompt="挥棍，一瞬间按下按钮。", series_bible=bible,
        project_aspect_ratio="9:16", preview=True,
    )
    assert len(request["images"]) == cap
    assert request["text_reference_ids"] == ["room"]
    assert set(cast).issubset({image["asset_id"] for image in request["images"]})
    assert not bind_episode_references(
        [{"id": u.id, "shots": u.shot_ids}], [request], shots, assets, required=True,
    )
    assets[-1]["required"] = True
    blocked = _plan(shots, model, series_bible=bible)
    assert not blocked.can_generate and "禁切镜组" in blocked.issues[0].message


@pytest.mark.parametrize("boundary,inherit", [("auto", False), ("cut_or_reverse", True)])
def test_retry_cannot_reverse_the_frozen_relay_policy(boundary, inherit):
    shot = _shot(2, continuity={"boundary": boundary})
    unit = _plan([_shot(1, 12), shot]).generation_units[1]
    context = SimpleNamespace(
        task_type=GENERATION_UNIT_VIDEO_TASK_TYPE, target_entity_type="generation_unit",
        project_id="p", target_entity_id=unit.id, target_entity_version=1, generation_key="k",
    )
    with pytest.raises(PermanentTaskError) as error:
        _load_and_validate_snapshot(
            SimpleNamespace(get=lambda cls, key: SimpleNamespace()),
            context,
            {
                "generation_unit": unit.model_dump(), "source_shots": [shot],
                "source_shot_versions": {"s2": 1}, "source_segment_ids": unit.source_segment_ids,
                "prompt_contract": {"version": PROMPT_CONTRACT_VERSION},
                "compiled_prompt": "从屋内望向门外。",
                "dependency": {
                    "previous_generation_unit_id": unit.predecessor_unit_id,
                    "inherit_previous_tail": inherit,
                },
            },
        )
    assert error.value.code == "generation_unit_snapshot_stale"


def test_descriptive_reverse_links_consume_slots_only_when_images_exist():
    from server.app.generation_unit_planner import _planning_assets

    shots = [_shot(1, asset_ids=["explicit"])]
    assets = [
        dict(id="room", kind="scene", shot_ids=["s1"], reference_images=[]),
        dict(id="letter", kind="prop", shot_ids=["s1"]),
        dict(id="actor", kind="character", shot_ids=["s1"]),
        dict(id="ring", kind="prop", required=True, shot_ids=["s1"]),
    ]
    refs = _planning_assets(shots, {"assets": assets}).refs
    assert refs["s1"] == {"explicit", "actor", "ring"}
    assets[0]["reference_images"] = ["room.png"]
    assert _planning_assets(shots, {"assets": assets}).refs["s1"] == refs["s1"] | {"room"}
