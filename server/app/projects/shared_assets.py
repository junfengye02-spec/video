"""Episode-local copies of verified references across episodes."""

from collections import Counter
from fastapi import HTTPException
from sqlalchemy import select

from server.app.assets.service import MediaAssetRepository, compatible_asset_record
from server.app.media_files import (
    IMAGE_EXTENSIONS,
    copy_media_file_atomic,
    safe_project_media_file,
)
from server.app.projects.models import EpisodeItem, EpisodeRun, ProjectRecord


def _episode_sources(db, run_id, project_id, *, references=False):
    run = db.get(EpisodeRun, run_id)
    item = db.get(EpisodeItem, project_id)
    target = db.get(ProjectRecord, project_id)
    if (
        not run
        or not item
        or not target
        or item.run_id != run.id
        or target.owner_user_id != run.owner_user_id
    ):
        return
    query = (
        select(
            EpisodeItem.project_id,
            EpisodeItem.position,
            EpisodeItem.stage,
            EpisodeItem.task_id,
            EpisodeItem.error,
        )
        .join(ProjectRecord, ProjectRecord.id == EpisodeItem.project_id)
        .where(
            EpisodeItem.run_id == run.id,
            EpisodeItem.project_id != item.project_id,
            EpisodeItem.stage != "draft",
            ProjectRecord.owner_user_id == run.owner_user_id,
        )
        .order_by(EpisodeItem.position.desc())
    )
    for source in db.execute(query).all():
        # Planning can finish out of order. A later episode is eligible only
        # once its image batch has started or it has progressed beyond it.
        if source.position > item.position and not (
            references
            and (
                (source.stage == "images" and source.task_id)
                or source.stage
                in ("preview", "requests", "videos", "compose", "rendering", "complete")
            )
        ):
            continue
        yield source, run.owner_user_id, item.script


def _previous_import(db, run_id, project_id):
    """A second import may use only this user's same episode and visual brief."""
    run = db.get(EpisodeRun, run_id)
    item = db.get(EpisodeItem, project_id)
    target = db.get(ProjectRecord, project_id)
    if (not run or not run.options.get("reuse_import_assets") or not item or not target
            or item.run_id != run.id or target.owner_user_id != run.owner_user_id):
        return
    original = item.details.get("original_script") or item.script
    query = (
        select(EpisodeItem, EpisodeRun)
        .join(EpisodeRun, EpisodeRun.id == EpisodeItem.run_id)
        .join(ProjectRecord, ProjectRecord.id == EpisodeItem.project_id)
        .where(
            EpisodeRun.id != run.id,
            EpisodeRun.owner_user_id == run.owner_user_id,
            EpisodeRun.status.in_(("paused", "complete", "attention", "review", "requests")),
            EpisodeItem.position == item.position,
            EpisodeItem.title == item.title,
            EpisodeItem.stage.in_(("preview", "requests", "videos", "compose", "rendering", "complete")),
            ProjectRecord.owner_user_id == run.owner_user_id,
        )
        .order_by(EpisodeRun.created_at.desc(), EpisodeRun.id.desc())
    )
    for previous, other in db.execute(query):
        if (original.strip() != (previous.details.get("original_script") or previous.script).strip()
                or item.details.get("script_context") != previous.details.get("script_context")
                or any(run.options.get(k) != other.options.get(k) for k in ("ratio", "style", "script_info"))):
            continue
        yield previous, run.owner_user_id, original


def _primary(record):
    return (
        record.get("kind") in {"scene", "prop", "character"}
        and record.get("source_type", "ai_generated") == "ai_generated"
        and record.get("reference_purpose", "primary") == "primary"
        and not record.get("needs_review")
        and record.get("status") == "ready"
        and record.get("media_asset_id") and record.get("generation_job_id")
        and record.get("reference_images") and record.get("prompt")
        and record.get("id") and record.get("label")
        and isinstance(record.get("version"), int) and record["version"] >= 2
        and (record["kind"] != "character" or (record.get("character_id") and record.get("look_id")))
    )


def import_catalog(db, store, run_id, project_id):
    """Give the director continuity anchors only. Never send paths or prior shot lists."""
    repo = MediaAssetRepository(db, store)
    keys = ("id", "kind", "label", "description", "character_id", "look_id")
    for previous, owner, _ in _previous_import(db, run_id, project_id):
        catalog = []
        for record in store.read_asset_library(previous.project_id):
            if not _primary(record):
                continue
            asset = repo.get_owned(record["media_asset_id"], owner)
            if (asset and asset.origin_project_id == previous.project_id and asset.status == "ready"
                    and asset.source_type == "ai_generated"
                    and asset.generation_job_id == record["generation_job_id"]
                    and asset.storage_path == record["reference_images"][0]
                    and (asset.label, asset.kind, asset.prompt) == (record["label"], record["kind"], record["prompt"])):
                try:
                    if _candidate_path(store, previous.project_id, asset, project_id) is None:
                        continue
                except (HTTPException, OSError, ValueError):
                    continue
                catalog.append({k: record[k] for k in keys if record.get(k)})
        if catalog:
            return catalog
    return []


def reuse_import_references(db, store, run_id, project_id):
    return reuse_references(db, store, run_id, project_id, reimport=True)


def shared_bible(db, store, run_id, project_id):
    """Carry forward visible identity only. Exclude arcs, relationships and story roles."""
    characters = {}
    ambiguous = set()
    for source, _, script in _episode_sources(db, run_id, project_id):
        bible = store.read_artifact(source.project_id, "series_bible.json") or {}
        for person in bible.get("characters", []):
            name = person.get("name")
            if (
                not name
                or name not in script
                or not person.get("locked")
                or not person.get("id")
            ):
                continue
            if name in characters and characters[name]["id"] != person["id"]:
                ambiguous.add(name)
            characters.setdefault(
                name,
                {
                    key: person.get(key)
                    for key in ("id", "name", "visual_lock", "voice", "locked")
                },
            )
    visible = [c for name, c in characters.items() if name not in ambiguous]
    return {"characters": visible} if visible else {}


def _candidate_path(store, source_id, asset, target_id):
    root = store.project_dir(source_id)
    source = safe_project_media_file(root, asset.storage_path)
    target = store.project_dir(target_id)
    if (
        root.resolve().parent != store.projects_root.resolve()
        or root.is_symlink()
        or target.resolve().parent != store.projects_root.resolve()
        or target.is_symlink()
        or source != root.resolve() / asset.storage_path
        or source.suffix.lower() not in IMAGE_EXTENSIONS
        or not source.is_file()
        or source.stat().st_nlink != 1
        or not source.stat().st_size
    ):
        return None
    relative = f"assets/images/{asset.kind}/{asset.id}{source.suffix.lower()}"
    destination = safe_project_media_file(target, relative)
    if destination != target.resolve() / relative or destination.exists():
        return None
    return source, destination, relative


def reuse_references(db, store, run_id, project_id, *, waiting=None, reimport=False):
    # Reuse the same journal and version-checked binding as generated asset publication.
    from server.app.main import (
        WORKFLOW_ARTIFACT_PATHS,
        _project_mutation,
        _replace_planned_resource_with_generated,
    )

    repo = MediaAssetRepository(db, store)
    targets = {
        item["id"]: item
        for item in store.read_asset_library(project_id)
        if item.get("kind") in ({"character", "prop", "scene"} if reimport else {"character", "prop"})
        and not item.get("reference_images")
        and not item.get("needs_review")
        and item.get("prompt")
        and item.get("reference_purpose", "primary") == "primary"
    }
    reused = []
    sources = (_previous_import(db, run_id, project_id) if reimport
               else _episode_sources(db, run_id, project_id, references=True))
    fields = ("kind", "label", "character_id", "look_id")
    if not reimport:
        fields += ("prompt",)
    for episode, owner, _ in sources:
        source_id = episode.project_id
        if not targets:
            break
        source_records = store.read_asset_library(source_id)
        if reimport:
            def identity(asset):
                return tuple(asset.get(k) for k in fields)

            # IDs belong to the new plan. Names are safe anchors only when
            # exactly one outfit/state on each side resolves to that name.
            unique = Counter(identity(t) for t in targets.values())
            source_records = [r for r in source_records if _primary(r)]
            old = Counter(identity(r) for r in source_records)
            by_identity = {
                identity(t): t["id"] for t in targets.values()
                if unique[identity(t)] == old[identity(t)] == 1
            }
        for record in source_records:
            key = by_identity.get(identity(record)) if reimport else record.get("id")
            target = targets.get(key)
            if (
                not target
                or (reimport and target.get("version", 1) != 1)
                or record.get("needs_review")
                or record.get("reference_purpose", "primary") != "primary"
                or any(
                    record.get(k) != target.get(k)
                    for k in fields
                )
            ):
                continue
            # Publishing the source image increments the planned resource version once.
            version = target.get("version", 1)
            pending = (
                waiting is not None and episode.stage == "images" and not episode.error
            )
            if (
                pending
                and record.get("version", 1) == version
                and not record.get("reference_images")
            ):
                waiting.add(target["id"])
            if (
                (not reimport and record.get("version") != version + 1)
                or record.get("status") != "ready"
                or not record.get("media_asset_id")
            ):
                continue
            # The journal may have written the new library just before DB commit.
            if pending:
                waiting.add(target["id"])
            asset = repo.get_owned(record["media_asset_id"], owner)
            if (
                not asset
                or asset.status != "ready"
                or asset.origin_project_id != source_id
                or asset.source_type != "ai_generated"
                or not asset.generation_job_id
                or asset.generation_job_id != record.get("generation_job_id")
                or record.get("reference_images", [])[:1] != [asset.storage_path]
                or (asset.kind, asset.label, asset.prompt)
                != (target["kind"], target["label"], record["prompt"])
            ):
                continue
            try:
                paths = _candidate_path(store, source_id, asset, project_id)
            except (HTTPException, OSError, ValueError):
                continue
            if paths is None:
                continue
            source, destination, relative = paths
            with _project_mutation(
                db=db,
                workbench=store,
                project_id=project_id,
                operation="reuse_episode_reference",
                changed_paths=[
                    *WORKFLOW_ARTIFACT_PATHS,
                    "artifacts/asset_library.json",
                    "artifacts/series_bible.json",
                    "artifacts/creative_workflow.json",
                    relative,
                ],
                failure_detail="Shared reference could not be persisted",
            ):
                copy_media_file_atomic(source, destination)
                repo.ensure_project_link(
                    asset_id=asset.id, project_id=project_id, storage_path=relative
                )
                _replace_planned_resource_with_generated(
                    db=db,
                    workbench=store,
                    project_id=project_id,
                    resource_id=target["id"],
                    target_version=version,
                    generated_record=compatible_asset_record(
                        asset, project_id=project_id, storage_path=relative
                    ),
                )
            reused.append(target["id"])
            targets.pop(target["id"])
    if waiting is not None:
        waiting.difference_update(reused)
    return reused


def previous_episode_tail(db, store, run, episode):
    """Use the final rendered clip, never a model's untrimmed video end."""
    from server.app.continuity_frames import _sha256_file
    from server.app.generation_units.models import VideoGenerationUnit
    from server.app.media_files import relative_project_path

    unavailable = HTTPException(409, "请先完成紧邻的上一集，并确认采用尾帧仍有效")
    source_id = db.scalar(
        select(EpisodeItem.project_id)
        .join(ProjectRecord, ProjectRecord.id == EpisodeItem.project_id)
        .where(
            EpisodeItem.run_id == run.id,
            EpisodeItem.position == episode.position - 1,
            EpisodeItem.stage == "complete",
            ProjectRecord.owner_user_id == run.owner_user_id,
        )
    )
    if not source_id or episode.run_id != run.id:
        raise unavailable
    root = store.project_dir(source_id)
    if root.is_symlink() or root.resolve().parent != store.projects_root.resolve():
        raise unavailable
    store.assert_project_available(source_id)
    try:
        plan = store.read_artifact(source_id, "render_plan.json")
        clip = plan["clips"][-1]
        unit = db.get(
            VideoGenerationUnit,
            (source_id, clip["generation_unit_id"], clip["generation_unit_revision"]),
        )
        if (
            not unit
            or unit.status != "complete"
            or not unit.active
            or not unit.output_path
        ):
            raise unavailable
        tail = unit.diagnostics_json["tail_frame"]
        asset = MediaAssetRepository(db, store).get_owned(
            tail["asset_id"], run.owner_user_id
        )
        video = safe_project_media_file(root, unit.output_path)
        frame = safe_project_media_file(root, tail["path"])
        if (
            not asset
            or asset.status != "ready"
            or asset.source_type != "video_frame"
            or asset.origin_project_id != source_id
            or asset.storage_path != tail["path"]
            or asset.source_shot_id != unit.id
            or asset.source_video_version != unit.revision
            or tail["frame_version"] != unit.revision
            or asset.source_media_sha256 != tail["media_sha256"]
            or asset.sample_time_seconds != tail["sample_time_seconds"]
            or not clip["source_in_seconds"]
            <= asset.sample_time_seconds
            < clip["source_out_seconds"]
            or tail["out_point_seconds"] != unit.timeline_duration_seconds
            or abs(clip["source_out_seconds"] - unit.timeline_duration_seconds) > 0.001
            or relative_project_path(root, clip["source_path"]) != unit.output_path
            or video != root.resolve() / unit.output_path
            or frame != root.resolve() / asset.storage_path
            or any(not p.is_file() or p.stat().st_nlink != 1 for p in (video, frame))
            or _sha256_file(frame) != tail["frame_sha256"]
            or _sha256_file(video) != tail["media_sha256"]
        ):
            raise unavailable
        return asset, tail["frame_sha256"]
    except (OSError, TypeError, KeyError, IndexError, ValueError, HTTPException):
        raise unavailable from None


def bind_previous_episode_tail(db, store, run, episode, board):
    from server.app.continuity_frames import _sha256_file, resolve_continuity
    from server.app.main import (
        WORKFLOW_ARTIFACT_PATHS,
        _bind_generated_shot_frame,
        _project_mutation,
    )

    asset, digest = previous_episode_tail(db, store, run, episode)
    pid = episode.project_id
    target = db.get(ProjectRecord, pid)
    if (
        not target
        or target.owner_user_id != run.owner_user_id
        or asset.id != episode.details["previous_tail_asset_id"]
    ):
        raise HTTPException(409, "接力尾帧已变化，请重新核对")
    shots = board.get("shots")
    if not shots or resolve_continuity(shots[0]).get(
        "explicit_user_first_frame_asset_id"
    ):
        raise HTTPException(409, "首镜缺失或已指定首帧，无法接力")
    paths = _candidate_path(store, asset.origin_project_id, asset, pid)
    if not paths:
        raise HTTPException(409, "无法复制上集尾帧")
    source, destination, relative = paths
    with _project_mutation(
        db=db,
        workbench=store,
        project_id=pid,
        operation="bind_previous_episode_tail",
        changed_paths=[
            *WORKFLOW_ARTIFACT_PATHS,
            "artifacts/asset_library.json",
            "artifacts/series_bible.json",
            "artifacts/episode_storyboard.json",
            relative,
        ],
        failure_detail="上集尾帧绑定失败",
    ):
        copy_media_file_atomic(source, destination)
        if _sha256_file(destination) != digest:
            raise HTTPException(409, "接力尾帧已变化，请重新核对")
        MediaAssetRepository(db, store).ensure_project_link(
            asset_id=asset.id,
            project_id=pid,
            storage_path=relative,
        )
        _bind_generated_shot_frame(
            db=db,
            workbench=store,
            project_id=pid,
            shot_id=shots[0]["id"],
            frame_target="first",
            target_version=int(shots[0].get("version") or 1),
            generated_record=compatible_asset_record(
                asset, project_id=pid, storage_path=relative
            ),
        )
