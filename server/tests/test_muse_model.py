import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from server.app.auth.models import User
from server.app.openmontage_runner import (
    VideoModelInputError,
    prepare_video_generation_request,
)
from server.app.video_catalog import DEFAULT_VIDEO_MODEL
from server.app.video_model_profiles import (
    DurationOptions,
    OperationRule,
    model_profiles,
    request_duration_seconds,
    video_model_profile,
)
from server.app.video_model_settings.models import VideoModelDurationSetting
from server.app.video_model_settings.service import VideoModelDurationService
from server.tests.test_generation_units_migrations import _run_alembic

MUSE = "muse-video-2.0"


def test_default_muse_has_distinct_unlimited_text_and_start_frame_profiles():
    assert DEFAULT_VIDEO_MODEL == MUSE
    profiles = {p.operation: p for p in model_profiles([MUSE])}
    assert set(profiles) == {"text_to_video", "image_to_video"}
    for p in profiles.values():
        assert p.duration_mode == "flexible"
        assert (
            p.min_duration_seconds,
            p.max_duration_seconds,
            p.step_duration_seconds,
        ) == (4, 15, 1)
        assert [request_duration_seconds(p, x) for x in (1, 4, 6.2, 15, 42)] == [
            4,
            4,
            7,
            15,
            15,
        ]
        assert p.supports_multi_shot_prompt and p.max_narrative_beats_per_unit is None
        assert p.verification_status is None
        assert not p.supports_end_frame
    assert profiles["image_to_video"].supports_start_frame
    assert not profiles["text_to_video"].supports_start_frame
    assert (
        video_model_profile("Muse 2 Video", "text_to_video").max_duration_seconds == 60
    )


def test_muse_uses_existing_video_transport_and_validates_requested_duration():
    def payload(seconds):
        return json.loads(
            prepare_video_generation_request(
                model=MUSE,
                prompt="move",
                seconds=seconds,
                size="720x1280",
                aspect_ratio="9:16",
                operation="image_to_video",
                images=["first"],
            ).content
        )

    assert payload(6) == {
        "model": MUSE,
        "prompt": "move",
        "seconds": "6",
        "size": "720x1280",
        "images": ["first"],
    }
    for seconds in (3, 4.5, 16):
        with pytest.raises(VideoModelInputError, match="时长"):
            payload(seconds)


@pytest.mark.parametrize(
    "existing", [None, {}, {"duration_mode": "fixed", "operation_rules": {}}]
)
def test_muse_upgrade_preserves_admin_changes(tmp_path, existing):
    url = f"sqlite+pysqlite:///{tmp_path / 'muse.sqlite3'}"
    _run_alembic(url, "upgrade", "024")
    engine = create_engine(url)
    now = datetime.now(UTC)
    with Session(engine) as db:
        db.add(
            VideoModelDurationSetting(
                id="legacy",
                provider="newapi",
                model_id=MUSE,
                call_duration_seconds=15,
                version=1,
                duration_options=existing,
                created_at=now,
                updated_at=now,
            )
        )
        db.commit()
    _run_alembic(url, "upgrade", "025")
    with Session(engine) as db:
        service = VideoModelDurationService(db)
        current = service.get(provider="newapi", model_id=MUSE)
        assert current.version == 2
        assert (
            service.effective_profile(MUSE, "image_to_video").max_duration_seconds == 15
        )
        editor = OperationRule(
            call_duration_seconds=8,
            verification_status="verified",
            supports_multi_shot_prompt=False,
            max_narrative_beats_per_unit=1,
        )
        # Null means no limit. A deliberate single-shot override must survive a reload.
        assert (
            OperationRule(call_duration_seconds=8).max_narrative_beats_per_unit is None
        )

        db.add(
            User(
                id="editor",
                email="a@example.com",
                role="admin",
                status="active",
                password_hash="x",
            )
        )
        db.flush()
        service.update(
            provider="newapi",
            model_id=MUSE,
            call_duration_seconds=15,
            expected_version=2,
            updated_by="editor",
            reason="test",
            options=DurationOptions(operation_rules={"text_to_video": editor}),
        )
        db.commit()
    _run_alembic(url, "downgrade", "024")
    _run_alembic(url, "upgrade", "025")
    with Session(engine) as db:
        profile = video_model_profile(MUSE, "text_to_video", db=db)
        assert profile.fixed_duration_seconds == 8
        assert profile.max_narrative_beats_per_unit == 1
        assert not profile.supports_multi_shot_prompt
        image = video_model_profile(MUSE, "image_to_video", db=db)
        assert image.fixed_duration_seconds == 15 and image.supports_start_frame
        assert (
            db.scalar(
                select(VideoModelDurationSetting.version).where(
                    VideoModelDurationSetting.id == "legacy"
                )
            )
            == 3
        )
    engine.dispose()


def test_muse_upgrade_skips_existing_operation_overrides_and_different_models(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'overrides.sqlite3'}"
    _run_alembic(url, "upgrade", "024")
    engine = create_engine(url)
    options = {
        "operation_rules": {
            "text_to_video": {
                "call_duration_seconds": 7,
                "max_narrative_beats_per_unit": 2,
            }
        }
    }
    with Session(engine) as db:
        for index, (provider, model, rules) in enumerate(
            [
                ("newapi", MUSE, options),
                ("other", MUSE, None),
                ("newapi", "Muse 2 Video", None),
            ]
        ):
            db.add(
                VideoModelDurationSetting(
                    id=f"original-{index}",
                    provider=provider,
                    model_id=model,
                    call_duration_seconds=15,
                    version=1,
                    duration_options=rules,
                )
            )
        db.commit()
    _run_alembic(url, "upgrade", "025")
    with Session(engine) as db:
        for i in range(3):
            setting = db.get(VideoModelDurationSetting, f"original-{i}")
            assert setting.version == 1 and setting.duration_options == (
                options if i == 0 else None
            )
        text = video_model_profile(MUSE, "text_to_video", db=db)
        assert (
            text.fixed_duration_seconds == 7 and text.max_narrative_beats_per_unit == 2
        )
    engine.dispose()


def test_muse_limits_hold_for_existing_profiles_and_raw_payloads():
    from server.app.video_model_profiles import VideoModelDurationConfiguration

    for value in (None, 19, 7):
        profile = video_model_profile(
            MUSE, "image_to_video",
            duration_configuration=VideoModelDurationConfiguration(
                provider="newapi", model_id=MUSE, version=3, call_duration_seconds=8,
                operation_rules={"image_to_video": OperationRule(
                    call_duration_seconds=8, max_reference_images=value,
                )},
            ),
        )
        assert profile.max_reference_images == min(value or 10, 10)
    options = dict(model=MUSE, prompt="walk", seconds=8, size="1080x1080")
    valid = prepare_video_generation_request(**options, images=["a"] * 10)
    assert json.loads(valid.content)["size"] == "720x720"
    with pytest.raises(VideoModelInputError, match="10"):
        prepare_video_generation_request(**options, images=["a"] * 11)


def test_legacy_preview_trims_only_redundant_outfit_bindings():
    from server.app.openmontage_runner import _bounded_muse_preview

    first = {"asset_id": "a", "role": "character", "view": "face", "source_sha256": "abc"}
    extra = {**first, "view": "full_body", "image_index": 11}
    prompt = "Image 1: character (a)\n" * 10
    old = {"images": [first] * 10 + [extra],
           "prompt": prompt + "Image 11: character (a) — current outfit and build\nwalk"}
    assert _bounded_muse_preview(old, 10) == {"images": [first] * 10, "prompt": prompt + "walk"}
    for changes in ({"source_sha256": "changed"}, {"view": "face"}, {"asset_id": "b"}):
        edited = {**old, "images": [first] * 10 + [{**extra, **changes}]}
        assert _bounded_muse_preview(edited, 10) == edited
