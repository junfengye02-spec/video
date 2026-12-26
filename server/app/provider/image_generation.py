from __future__ import annotations

import base64
import binascii
import logging
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO

from PIL import Image
from sqlalchemy.orm import Session

from server.app.billing.execution import (
    ProviderResultPending,
    ProviderResultUnavailable,
    StagedProviderResult,
    execute_billed_provider_call,
    finalize_billed_sync_result,
    retry_payment_required_quote,
)
from server.app.billing.models import GenerationJob
from server.app.image_canvas import image_canvas
from server.app.media_files import MAX_IMAGE_BYTES, media_download_url
from server.app.provider.newapi import NewApiError, PreparedNewApiRequest
from server.app.storage import WorkbenchStore


_log = logging.getLogger(__name__)
_GROK_MODELS = frozenset({"grok-imagine-image", "grok-imagine-image-quality"})
_MAX_IMAGE_RESULTS = 10


@dataclass(frozen=True, slots=True)
class ImageGenerationResult:
    job_id: str
    images: tuple[str, ...]
    paths: tuple[str, ...]


def prepare_image_generation_request(
    model: str, prompt: str, count: int, size: str, quality: str, aspect_ratio: str | None = None,
) -> PreparedNewApiRequest:
    if not 1 <= count <= _MAX_IMAGE_RESULTS:
        raise ValueError("Invalid image count")
    is_gpt_image = model.startswith("gpt-image-")
    provider_quality = "medium" if is_gpt_image and quality == "standard" else quality
    payload = {
        "model": model,
        "prompt": prompt,
        "n": count,
        "size": image_canvas(size, aspect_ratio),
    }
    if model in _GROK_MODELS:
        # The quality variant is selected by its model ID, not the GPT quality flag.
        payload["response_format"] = "url"
    else:
        payload["quality"] = provider_quality
    if not is_gpt_image and model not in _GROK_MODELS:
        payload["response_format"] = "b64_json"
    return PreparedNewApiRequest.json(
        "POST",
        "/v1/images/generations",
        payload,
    )


class _ImagePayloadError(ValueError):
    """Only constant diagnostic codes are allowed, never response data."""


def _parse_image_payload(
    response,
    expected_count: int,
    *,
    image_client=None,
    allow_variants: bool = False,
) -> list[tuple[bytes, str]]:
    try:
        items = response.json()["data"]
    except (ValueError, TypeError, KeyError):
        raise _ImagePayloadError("invalid_envelope") from None
    if not 1 <= expected_count <= _MAX_IMAGE_RESULTS or not isinstance(items, list) or len(items) < expected_count:
        raise _ImagePayloadError("missing_candidates")
    # Some gateways return several candidates for n=1. Validate only as
    # many as needed and never publish or download surplus results.
    parsed = []
    for index, item in enumerate(items[:_MAX_IMAGE_RESULTS]):
        try:
            parsed.append(_parse_candidate(item, image_client))
        except (ValueError, NewApiError) as exc:
            _log.warning(
                "image candidate rejected index=%d returned=%d expected=%d error=%s",
                index, len(items), expected_count, str(exc) if isinstance(exc, _ImagePayloadError) else type(exc).__name__,
            )
            continue
        if not allow_variants and len(parsed) == expected_count:
            break
    if len(parsed) < expected_count:
        raise _ImagePayloadError("insufficient_usable_images")
    if len(items) != expected_count:
        _log.info("image candidates returned=%d expected=%d used=%d", len(items), expected_count, len(parsed))
    return parsed


def _parse_candidate(item, image_client) -> tuple[bytes, str]:
    if not isinstance(item, dict):
        raise _ImagePayloadError("not_object")
    encoded = item.get("b64_json")
    image_url = item.get("url")
    if isinstance(encoded, str) and encoded:
        if encoded.startswith("data:"):
            try:
                header, encoded = encoded.split(",", 1)
            except ValueError:
                raise _ImagePayloadError("bad_data_uri") from None
            if header.lower() not in {
                "data:image/png;base64",
                "data:image/jpeg;base64",
                "data:image/webp;base64",
            }:
                raise _ImagePayloadError("unsupported_data_uri_type")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise _ImagePayloadError("bad_base64") from None
    elif isinstance(image_url, str):
        downloader = getattr(image_client, "download_image_content", None)
        if not callable(downloader):
            raise _ImagePayloadError("download_unavailable")
        content = downloader(image_url, max_bytes=MAX_IMAGE_BYTES)
    else:
        raise _ImagePayloadError("missing_image_field")
    if not isinstance(content, bytes):
        raise _ImagePayloadError("non_binary_download")
    if not content or len(content) > MAX_IMAGE_BYTES:
        raise _ImagePayloadError("empty_or_oversize")
    try:
        with Image.open(BytesIO(content)) as image:
            image.verify()
            image_format = image.format
    except Exception:
        raise _ImagePayloadError("image_verify_failed") from None
    suffix = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}.get(image_format)
    if suffix is None:
        raise _ImagePayloadError("unsupported_image_type")
    return content, suffix


def generate_billed_project_image(
    *,
    db: Session,
    newapi,
    settings,
    media_store: WorkbenchStore,
    user_id: str,
    project_id: str,
    prompt: str,
    model: str,
    count: int,
    size: str,
    quality: str,
    aspect_ratio: str | None = None,
    billing_job_id: str | None = None,
    settlement_key: str | None = None,
    now: datetime | None = None,
) -> ImageGenerationResult:
    request = prepare_image_generation_request(model, prompt, count, size, quality, aspect_ratio)
    allow_variants = model in _GROK_MODELS
    call = {
        "db": db,
        "newapi": newapi,
        "settings": settings,
        "artifact_inspector": media_store.inspect_staged_artifact,
        "user_id": user_id,
        "project_id": project_id,
        "capability": "image",
        "operation": "image_generation",
        "request": request,
    }
    stable_job_id = billing_job_id or settlement_key
    existing = db.get(GenerationJob, stable_job_id) if stable_job_id else None
    if existing is not None:
        if (
            existing.user_id != user_id
            or existing.project_id != project_id
            or not existing.chargeable
            or existing.capability != "image"
            or existing.operation != "image_generation"
            or existing.model != model
        ):
            raise ValueError("Image billing job does not match the task")
        if existing.status == "billed" and existing.result_visible:
            paths = _recover_generated_paths(
                media_store, project_id, existing.id, count, allow_variants=allow_variants
            )
            return ImageGenerationResult(
                job_id=existing.id,
                images=tuple(media_download_url(project_id, path) for path in paths),
                paths=tuple(paths),
            )
        if existing.status.endswith("_no_charge"):
            raise ProviderResultUnavailable("image generation ended without a charge")
        if existing.status != "payment_required_quote":
            raise ProviderResultPending("image billing result is not ready", existing.id)
        context = retry_payment_required_quote(
            job_id=existing.id,
            now=now,
            **call,
        )
    elif billing_job_id is None:
        context = execute_billed_provider_call(
            parent_job_id=None,
            now=now,
            job_id=settlement_key,
            **call,
        )
    else:
        context = retry_payment_required_quote(job_id=billing_job_id, now=now, **call)

    def persist_hidden(job_id, response):
        stage = "parse"
        try:
            images = _parse_image_payload(
                response, count, image_client=newapi, allow_variants=allow_variants
            )
            stage = "write"
            paths = [
                media_store.write_generated_image(
                    project_id=project_id,
                    job_id=job_id,
                    index=index,
                    suffix=suffix,
                    content=content,
                )
                for index, (content, suffix) in enumerate(images)
            ]
            stage = "stage"
            artifact = media_store.stage_sync_result(
                project_id=project_id,
                job_id=job_id,
                operation="image_generation",
                capability="image",
                source_reference=context.execution.reference_id,
                content=response.content,
            )
        except Exception as exc:
            # Do not log the response body, prompt, signed URLs or exception text.
            _log.warning(
                "image result failed job=%s stage=%s error=%s bytes=%d expected=%d",
                job_id, stage, str(exc) if isinstance(exc, _ImagePayloadError) else type(exc).__name__,
                len(response.content), count,
            )
            raise
        return StagedProviderResult(
            locator=artifact.locator,
            sha256=artifact.sha256,
            value=tuple(paths),
        )

    staged = finalize_billed_sync_result(
        db=db,
        newapi=newapi,
        settings=settings,
        artifact_inspector=media_store.inspect_staged_artifact,
        context=context,
        persist_hidden=persist_hidden,
        now=now,
    )
    return ImageGenerationResult(
        job_id=context.job_id,
        images=tuple(
            media_download_url(project_id, relative)
            for relative in staged.value
        ),
        paths=tuple(staged.value),
    )


def _recover_generated_paths(
    media_store: WorkbenchStore,
    project_id: str,
    job_id: str,
    count: int,
    *,
    allow_variants: bool = False,
) -> list[str]:
    paths: list[str] = []
    for index in range(_MAX_IMAGE_RESULTS if allow_variants else count):
        matched = next(
            (
                media_store.project_dir(project_id)
                / "assets"
                / "images"
                / "generated"
                / f"{job_id}-{index}{suffix}"
                for suffix in (".png", ".jpg", ".webp")
                if (
                    media_store.project_dir(project_id)
                    / "assets"
                    / "images"
                    / "generated"
                    / f"{job_id}-{index}{suffix}"
                ).is_file()
            ),
            None,
        )
        if matched is None:
            if index >= count:
                break
            raise ProviderResultUnavailable("generated image result is unavailable")
        paths.append(str(matched.relative_to(media_store.project_dir(project_id))))
    return paths
