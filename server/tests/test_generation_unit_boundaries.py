from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from server.app.tasks.models import TaskItem
from server.app.tasks.worker import TaskWorker
from server.tests.test_generation_unit_planner import (
    _source_shot_groups,
    _storyboard,
    build_generation_plan,
)
from server.tests.test_generation_units import (
    _fake_native_video_provider,
    _preview,
    _project,
    _v2_app,
)


def _plan(storyboard, **kwargs):
    return build_generation_plan(
        storyboard=storyboard, model_id="omni_flash-10s", **kwargs
    )


def test_manual_cut_and_merge_override_only_the_preview():
    storyboard = _storyboard(4)
    storyboard["shots"][1]["can_merge_with_next"] = False
    original = deepcopy(storyboard)
    plan = _plan(storyboard, force_cut_after=["s1"], force_merge_after=["s2"])
    assert plan.can_generate
    assert _source_shot_groups(plan) == [["s1"], ["s2", "s3"], ["s4"]]
    assert "手动" in plan.generation_units[0].group_reason
    assert "手动" in plan.generation_units[1].group_reason
    assert storyboard == original
    automatic = _plan(storyboard)
    assert _source_shot_groups(automatic) == [["s1", "s2"], ["s3", "s4"]]
    same = _plan(storyboard, force_cut_after=["s2"])
    assert _source_shot_groups(same) == _source_shot_groups(automatic)
    assert same.id != automatic.id


@pytest.mark.parametrize(
    "kwargs,change,reason",
    [
        ({"force_cut_after": ["s1"]}, {"can_end_unit": False}, "禁切"),
        ({"force_merge_after": ["s1"]}, {"scene_id": "another"}, "场次"),
        ({"force_merge_after": ["s1"]}, {"episode_number": 0}, "跨集"),
        ({"force_merge_after": ["s1"]}, {"locked": True}, "锁定"),
        ({"force_merge_after": ["s1"], "force_cut_after": ["s1"]}, {}, "同时"),
    ],
)
def test_manual_boundary_conflicts_block_generation(kwargs, change, reason):
    storyboard = _storyboard(3)
    storyboard["shots"][0].update(change)
    plan = _plan(storyboard, **kwargs)
    assert not plan.can_generate
    assert any(
        issue.code == "generation_boundary_conflict" and reason in issue.message
        for issue in plan.issues
    )


def test_manual_boundary_cannot_edit_an_adopted_group():
    storyboard = _storyboard(4)
    first = (
        _plan(storyboard).generation_units[0].model_copy(update={"status": "complete"})
    )
    plan = _plan(storyboard, force_cut_after=["s1"], protected_units=[first])
    assert not plan.can_generate
    assert "冻结" in plan.issues[0].message
    assert plan.generation_units[0].id == first.id


def test_manual_group_must_fit_the_mode():
    plan = _plan(_storyboard(3), force_merge_after=["s1", "s2"])
    assert not plan.can_generate
    assert any(
        "上限" in issue.message or "最多" in issue.message for issue in plan.issues
    )


def test_api_rebuilds_manual_choices_and_never_queues_an_invalid_group(
    tmp_path, monkeypatch
):
    _fake_native_video_provider(monkeypatch)
    monkeypatch.setattr(TaskWorker, "start", lambda self: None)
    app = _v2_app(tmp_path)
    with TestClient(app) as client:
        pid, storyboard = _project(app, client, mergeable=True)
        ids = [shot["id"] for shot in storyboard["shots"]]

        def submit(plan):
            return client.post(
                f"/api/projects/{pid}/generation-units/generate",
                json={
                    "generation_plan_id": plan["id"],
                    "generation_unit_ids": [u["id"] for u in plan["generation_units"]],
                    "idempotency_key": "manual-" + plan["id"],
                },
            )

        for invalid in (["missing"], [ids[-1]], [ids[0], ids[0]]):
            assert (
                _preview(client, pid, storyboard, force_cut_after=invalid).status_code
                == 422
            )
        blocked = _preview(
            client,
            pid,
            storyboard,
            force_merge_after=ids[:2],
            confirmed_strategy="accept_longer_duration",
        )
        assert blocked.status_code == 200, blocked.text
        assert not blocked.json()["can_generate"]
        refused = submit(blocked.json())
        assert (
            refused.status_code == 409
            and refused.json()["detail"]["code"] == "generation_plan_blocked"
        )
        assert app.state.test_db.scalar(select(func.count(TaskItem.id))) == 0
        response = _preview(
            client,
            pid,
            storyboard,
            force_cut_after=ids[:1],
            force_merge_after=ids[1:2],
            confirmed_strategy="accept_longer_duration",
        )
        assert response.status_code == 200, response.text
        plan = response.json()
        assert [unit["shot_ids"] for unit in plan["generation_units"]] == [
            ids[:1],
            ids[1:3],
            ids[3:],
        ]
        accepted = submit(plan)
        assert accepted.status_code == 202, accepted.text
        assert app.state.test_db.scalar(select(func.count(TaskItem.id))) == 3


def test_forced_pair_can_start_a_new_group_to_stay_within_the_shot_limit():
    storyboard = _storyboard(
        3, recommended_duration_seconds=2, duration_range_seconds=[2, 2]
    )
    plan = _plan(storyboard, force_merge_after=["s2"])
    assert plan.can_generate
    assert _source_shot_groups(plan) == [["s1"], ["s2", "s3"]]
    assert "手动" in plan.generation_units[1].group_reason


def test_forced_merge_cannot_skip_unselected_shots():
    with pytest.raises(ValueError, match="紧随"):
        _plan(_storyboard(3), shot_ids=["s1", "s3"], force_merge_after=["s1"])


def test_conflicting_boundaries_take_priority_over_duration_confirmation():
    plan = _plan(
        _storyboard(3),
        target_duration_seconds=15,
        force_cut_after=["s1"],
        force_merge_after=["s1"],
    )
    assert not plan.can_generate
    assert not plan.requires_confirmation
