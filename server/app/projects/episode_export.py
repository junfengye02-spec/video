"""Read-only delivery of finished episodes, with no provider or generation calls."""

import json
import os
import shutil
import stat
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryFile
from zipfile import ZipFile

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select

from server.app.billing.models import GenerationJob
from server.app.media_files import VIDEO_EXTENSIONS
from server.app.projects.models import EpisodeCharge, EpisodeItem, ProjectRecord
from server.app.storage import ProjectRecoveryRequired
from server.app.wallet.models import WalletEntry
from server.app.wallet.service import episode_run_cost

_CHUNK = 1024 * 1024


class _Download(StreamingResponse):
    def __init__(self, stream, run_id):
        self.stream = stream
        size = stream.tell()
        stream.seek(0)
        super().__init__(
            iter(lambda: stream.read(_CHUNK), b""),
            media_type="application/zip",
            headers={
                "Content-Length": str(size),
                "Content-Disposition": f'attachment; filename="episodes-{run_id}.zip"',
                "Cache-Control": "private, no-store",
            },
        )

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.stream.close()


@contextmanager
def _directory(name, parent=None):
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _open_file(folder, name):
    # All names except the final filename are constants. Do not follow a
    # replacement symlink between checking the render report and copying.
    if Path(name).name != name:
        raise ValueError("Invalid filename")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
        os.close(fd)
        raise ValueError("Missing or unsafe episode file")
    return os.fdopen(fd, "rb")


def _copy(archive, folder, name, entry):
    with (
        _open_file(folder, name) as source,
        archive.open(entry, "w", force_zip64=True) as dest,
    ):
        shutil.copyfileobj(source, dest, _CHUNK)


def _copy_subtitles(archive, folder, stem, prefix, subtitles):
    for suffix in (".srt", ".vtt", ".ass"):
        name = prefix + suffix
        if name not in subtitles:
            with suppress(FileNotFoundError):
                _copy(archive, folder, stem + suffix, name)
                subtitles.append(name)


def _pack(archive, store, row):
    store.assert_project_available(row.project_id)
    root = store.project_dir(row.project_id)
    number = row.position + 1
    prefix = f"episode-{number:03d}"
    with _directory(root) as project:
        with _directory("artifacts", project) as artifacts:
            # An episode-run child is a single-video project. Its first output
            # is the actual final_path, before UI path normalization.
            with _open_file(artifacts, "render_report.json") as report:
                path = Path(json.load(report)["outputs"][0]["path"])
            if path.is_absolute():
                path = path.relative_to(root.resolve())
            if (
                path.parent != Path("renders")
                or path.stem != "final"
                or path.suffix.lower() not in VIDEO_EXTENSIONS
            ):
                raise ValueError("Unexpected final output")
            try:
                with _open_file(artifacts, "render_plan.json") as plan:
                    render = json.load(plan)
            except FileNotFoundError:
                render = {}
            if render.get("project_id", row.project_id) != row.project_id:
                raise ValueError("Wrong render plan")
        video = prefix + path.suffix.lower()
        subtitles = []
        with _directory("renders", project) as renders:
            _copy(archive, renders, path.name, video)
            _copy_subtitles(archive, renders, path.stem, prefix, subtitles)
        with suppress(FileNotFoundError), _directory("assets", project) as assets:
            _copy_subtitles(archive, assets, "subtitles", prefix, subtitles)
            with _directory("subtitles", assets) as folder:
                _copy_subtitles(archive, folder, "subtitles", prefix, subtitles)
    return {
        "episode_number": number,
        "title": row.title,
        "video": video,
        "subtitles": subtitles,
        "plan_id": row.details.get("plan_id"),
        "storyboard_revision": render.get("storyboard_revision"),
        "units": [
            {
                k: clip.get(k)
                for k in (
                    "generation_unit_id",
                    "generation_unit_revision",
                    "source_in_seconds",
                    "source_out_seconds",
                )
            }
            for clip in render.get("clips", [])
        ],
    }


def _spending(db, run):
    return dict(
        db.execute(
            select(GenerationJob.project_id, -func.sum(WalletEntry.amount_units))
            .join(EpisodeCharge, EpisodeCharge.job_id == GenerationJob.id)
            .join(WalletEntry, WalletEntry.source_id == GenerationJob.id)
            .where(
                EpisodeCharge.run_id == run.id,
                GenerationJob.user_id == run.owner_user_id,
                WalletEntry.user_id == run.owner_user_id,
                WalletEntry.source_type == "generation_job",
                WalletEntry.kind == "consume",
            )
            .group_by(GenerationJob.project_id)
        ).all()
    )


def export_episodes(db, store, run):
    if run.status != "complete":
        raise HTTPException(409, "本次制作完成后才可打包")
    rows = db.execute(
        select(EpisodeItem, ProjectRecord.owner_user_id, ProjectRecord.project_type)
        .outerjoin(ProjectRecord, ProjectRecord.id == EpisodeItem.project_id)
        .where(EpisodeItem.run_id == run.id, EpisodeItem.stage == "complete")
        .order_by(EpisodeItem.position)
    ).all()
    if not rows or any(
        owner != run.owner_user_id or kind != "single_video" for _, owner, kind in rows
    ):
        raise HTTPException(409, "没有可安全导出的完整成片")
    held, spent = episode_run_cost(db, run.id)
    costs = _spending(db, run)
    manifest = {
        "run_id": run.id,
        "title": run.options.get("project_title"),
        "template_versions": run.options.get("template_versions", {}),
        "budget_units": run.options.get("budget_units"),
        "held_units": held,
        "spent_units": spent,
        "episodes": [],
    }
    review = {"episodes": []}
    stream = TemporaryFile()  # noqa: SIM115 - _Download closes it after streaming.
    try:
        with ZipFile(stream, "w") as archive:
            for row, _, _ in rows:
                try:
                    entry = _pack(archive, store, row)
                except (
                    OSError,
                    ProjectRecoveryRequired,
                    ValueError,
                    AttributeError,
                    KeyError,
                    IndexError,
                    TypeError,
                ):
                    raise HTTPException(
                        409, f"第 {row.position + 1} 集成片或交付文件不可用，请重新核对"
                    ) from None
                entry["spent_units"] = costs.get(row.project_id, 0)
                manifest["episodes"].append(entry)
                quality = row.details.get("quality") or {}
                review["episodes"].append(
                    {
                        "episode_number": row.position + 1,
                        **{
                            key: quality.get(key, "未核验")
                            for key in ("video", "audio", "tail", "verdict")
                        },
                    }
                )
            for name, data in (("manifest.json", manifest), ("review.json", review)):
                archive.writestr(name, json.dumps(data, ensure_ascii=False, indent=2))
        return _Download(stream, run.id)
    except BaseException:
        stream.close()
        raise
