import pytest

from server.app.video_model_profiles import build_generation_plan
from server.tests.test_generation_unit_planner import _shot


def _plan(*asset_ids, locked=False, merge=(), reverse=()):
    shots = [
        _shot(f"s{i}", i, asset_ids=ids, can_end_unit=not locked)
        for i, ids in enumerate(asset_ids, 1)
    ]
    assets = [
        {"id": "lin", "kind": "character", "character_id": "Lin"},
        {"id": "lin-copy", "kind": "character", "character_id": "Lin"},
        {
            "id": "lin-suit",
            "kind": "character",
            "character_id": "Lin",
            "look_id": "suit",
            "shot_ids": list(reverse),
        },
        {"id": "wu", "kind": "character", "character_id": "Wu", "look_id": "coat"},
        {"id": "bag", "kind": "prop", "character_id": "Lin", "look_id": "bag"},
    ]
    return build_generation_plan(
        storyboard={"shots": shots, "duration_policy": "director"},
        series_bible={"assets": assets},
        model_id="muse-video-2.0",
        force_merge_after=merge,
    )


def test_change_of_look_splits_and_keeps_scene_relay():
    plan = _plan(["lin"], ["lin-suit"])
    assert plan.can_generate, plan.issues
    first, second = plan.generation_units
    assert "换装" in first.group_reason
    assert second.predecessor_unit_id == first.id
    assert second.operation == "image_to_video"


def test_reverse_link_after_cutaway_cannot_share_unit_with_previous_look():
    plan = _plan(["lin"], ["wu"], [], reverse=["s3"])
    assert plan.can_generate, plan.issues
    assert len(plan.generation_units) == 2
    assert all(
        not {"s1", "s3"}.issubset(u.source_shot_ids) for u in plan.generation_units
    )


def test_cutaway_can_stay_with_new_look_if_director_requires_it():
    plan = _plan(["lin"], ["wu"], ["lin-suit"], merge=["s2"])
    assert plan.can_generate, plan.issues
    assert [u.source_shot_ids for u in plan.generation_units] == [["s1"], ["s2", "s3"]]


def test_same_look_different_people_and_props_do_not_split():
    plan = _plan(["lin"], ["wu", "bag"], ["lin-copy"])
    assert plan.can_generate, plan.issues
    assert len(plan.generation_units) == 1


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"locked": True}, "禁切"),
        ({"merge": ["s1", "s2"]}, "手动"),
    ],
)
def test_mandatory_group_blocks_on_conflicting_looks(options, reason):
    plan = _plan(["lin"], ["wu"], ["lin-suit"], **options)
    assert not plan.can_generate
    assert any(
        reason in i.message and "换装" in i.message and "Lin" in i.message
        for i in plan.issues
    )


def test_conflicting_links_on_single_shot_need_correction():
    plan = _plan(["lin"], reverse=["s1"])
    assert not plan.can_generate
    assert any("同一镜" in i.message and "Lin" in i.message for i in plan.issues)
