from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from math import isfinite
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from server.app.generation_units.continuity import independent_opening
from server.app.video_catalog import H3_PER_CALL_MODEL, H3_VIDEO_MODEL, LUMEN_H3_STITCH, MUSE_VIDEO_MODEL, VIDEO_CATALOG

VideoOperation = Literal[
    "text_to_video",
    "image_to_video",
    "first_last_frame_to_video",
    "extend",
]
DurationMode = Literal["fixed", "supported_values", "flexible", "unknown"]
ContractSource = Literal[
    "provider_catalog",
    "verified_override",
    "admin_configuration",
]
DurationConfigurationStatus = Literal["configured", "unconfigured"]


class DurationRule(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    duration_mode: Literal["fixed", "supported_values", "flexible"] = "fixed"
    supported_duration_seconds: list[float] = Field(default_factory=list)
    min_duration_seconds: float | None = Field(default=None, gt=0)
    max_duration_seconds: float | None = Field(default=None, gt=0)
    step_duration_seconds: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def legal_durations(self) -> DurationRule:
        values = self.supported_duration_seconds
        if self.duration_mode == "supported_values":
            if not values or any(value <= 0 for value in values):
                raise ValueError("Provide positive supported durations")
        elif values:
            raise ValueError("Discrete values require supported_values mode")
        low, high, step = (
            self.min_duration_seconds,
            self.max_duration_seconds,
            self.step_duration_seconds,
        )
        if self.duration_mode == "flexible":
            if not low or not high or high < low or not step:
                raise ValueError("Provide a valid duration range and step")
        elif low or high or step:
            raise ValueError("A duration range requires flexible mode")
        return self


class OperationRule(DurationRule):
    call_duration_seconds: float = Field(gt=0)
    verification_status: Literal["verified", "pending", "unsupported"] = "pending"
    max_narrative_beats_per_unit: int | None = Field(default=None, ge=1)
    supports_multi_shot_prompt: bool = True
    supports_start_frame: bool = False
    supports_end_frame: bool = False
    max_reference_images: int | None = Field(default=None, ge=1)


class DurationOptions(DurationRule):
    operation_rules: dict[VideoOperation, OperationRule] = Field(default_factory=dict)


class VideoModelDurationConfiguration(DurationOptions):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    provider: str
    model_id: str
    call_duration_seconds: float = Field(gt=0)
    version: int = Field(ge=1)


class VideoModelProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str
    model_id: str
    operation: VideoOperation
    duration_mode: DurationMode
    fixed_duration_seconds: float | None = Field(default=None, gt=0)
    supported_duration_seconds: list[float] = Field(default_factory=list)
    min_duration_seconds: float | None = Field(default=None, gt=0)
    max_duration_seconds: float | None = Field(default=None, gt=0)
    step_duration_seconds: float | None = Field(default=None, gt=0)
    verification_status: Literal["verified", "pending", "unsupported"] | None = None
    supports_start_frame: bool = False
    supports_end_frame: bool = False
    supports_extend: bool = False
    supports_sequential_beats: bool = True
    supports_multi_shot_prompt: bool = True
    max_narrative_beats_per_unit: int | None = Field(default=None, ge=1)
    max_reference_images: int | None = Field(default=None, ge=1)
    contract_source: ContractSource
    profile_revision: str
    duration_configuration_status: DurationConfigurationStatus = "unconfigured"


class GenerationSegment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    source_shot_id: str
    source_beat_id: str
    sequence: int = Field(ge=1)
    segment_index: int = Field(ge=1)
    segment_count: int = Field(ge=1)
    recommended_content_duration_seconds: float | None = Field(default=None, gt=0)
    prompt: str = Field(min_length=1)
    transition: Literal["continuous", "cut", "match_cut"] = "cut"
    continuity_requirements: list[str] = Field(default_factory=list)
    start_state: str = Field(min_length=1)
    action_progress: str = Field(min_length=1)
    end_state: str = Field(min_length=1)


# Compatibility import name used by the existing prompt compiler.
GenerationPromptSegment = GenerationSegment


class GenerationUnit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    revision: int = Field(default=1, ge=1)
    status: Literal[
        "planned",
        "queued",
        "running",
        "waiting_provider",
        "complete",
        "failed",
        "stale",
    ] = "planned"
    shot_ids: list[str] = Field(min_length=1)
    source_shot_ids: list[str] = Field(min_length=1)
    source_beat_ids: list[str] = Field(min_length=1)
    source_segment_ids: list[str] = Field(min_length=1)
    prompt_segments: list[GenerationSegment] = Field(min_length=1)
    provider: str
    model_id: str
    operation: VideoOperation
    requested_duration_seconds: float | None = Field(default=None, gt=0)
    source_duration_seconds: float | None = Field(default=None, gt=0)
    timeline_duration_seconds: float | None = Field(default=None, gt=0)
    group_reason: str = ""
    predecessor_unit_id: str | None = None
    scene_id: str | None = None
    output_asset_id: str | None = None
    output_path: str | None = None
    billing_job_id: str | None = None
    task_item_id: str | None = None
    replaces_unit_id: str | None = None
    profile: VideoModelProfile

    @model_validator(mode="after")
    def validate_source_mapping(self) -> GenerationUnit:
        if self.shot_ids != self.source_shot_ids:
            raise ValueError("shot_ids must match source_shot_ids")
        if len(self.source_shot_ids) != len(set(self.source_shot_ids)):
            raise ValueError("source shot IDs must be unique within a unit")
        if len(self.source_beat_ids) != len(set(self.source_beat_ids)):
            raise ValueError("source beat IDs must be unique within a unit")
        if self.source_segment_ids != [segment.id for segment in self.prompt_segments]:
            raise ValueError("prompt segments must match source segment IDs in order")
        prompt_shots = list(
            dict.fromkeys(segment.source_shot_id for segment in self.prompt_segments)
        )
        prompt_beats = list(
            dict.fromkeys(segment.source_beat_id for segment in self.prompt_segments)
        )
        if prompt_shots != self.source_shot_ids or prompt_beats != self.source_beat_ids:
            raise ValueError("segment source mapping must match unit source mapping")
        return self


class GenerationPlanIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    shot_id: str | None = None
    unit_id: str | None = None


class GenerationPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal["1.0"] = "1.0"
    id: str
    storyboard_revision: str
    provider: str
    model_id: str
    shot_ids: list[str]
    storyboard_shot_count: int = Field(ge=0)
    generation_unit_count: int = Field(ge=0)
    protected_generation_unit_ids: list[str] = Field(default_factory=list)
    pending_shot_ids: list[str] = Field(default_factory=list)
    covered_shot_ids: list[str] = Field(default_factory=list)
    covered_segment_ids: list[str] = Field(default_factory=list)
    target_duration_seconds: float | None = Field(default=None, gt=0)
    native_total_duration_seconds: float | None = Field(default=None, gt=0)
    timeline_total_duration_seconds: float | None = Field(default=None, gt=0)
    duration_difference_seconds: float | None = None
    compatible_with_target: bool
    requires_confirmation: bool
    can_generate: bool
    confirmed_strategy: (
        Literal["accept_model_duration", "accept_longer_duration"] | None
    ) = None
    issues: list[GenerationPlanIssue] = Field(default_factory=list)
    adaptation_options: list[str] = Field(default_factory=list)
    generation_segments: list[GenerationSegment] = Field(default_factory=list)
    generation_units: list[GenerationUnit]


@dataclass(frozen=True, slots=True)
class _TechnicalCapability:
    provider: str
    model_id: str
    operation: VideoOperation
    supports_start_frame: bool = False
    supports_end_frame: bool = False
    supports_extend: bool = False
    supports_sequential_beats: bool = True
    supports_multi_shot_prompt: bool = True
    max_narrative_beats_per_unit: int | None = None
    max_reference_images: int | None = None


def _capability(
    model_id: str,
    operation: VideoOperation,
    **kwargs: Any,
) -> _TechnicalCapability:
    return _TechnicalCapability("newapi", model_id, operation, **kwargs)


# This table intentionally contains no duration data. It records only verified
# transport/model capabilities that an administrator-entered duration cannot express.
_STATIC_CAPABILITIES = [
    _capability(
        "omni_flash-10s",
        "text_to_video",
        supports_sequential_beats=True,
        supports_multi_shot_prompt=True,
        max_narrative_beats_per_unit=2,
    ),
    _capability("omni_flash-10s", "image_to_video"),
    _capability("omni_flash-10s", "first_last_frame_to_video"),
    *[
        _capability(
            model_id,
            "text_to_video",
            supports_sequential_beats=True,
            supports_multi_shot_prompt=True,
            max_narrative_beats_per_unit=2,
        )
        for model_id in ("sora-2-12s", "sora_2", "sora_v2", "sora_v2_pro")
    ],
    *[
        _capability(model_id, operation)
        for model_id in ("veo_3_1-lite", "veo_3_1-fast-fl", "video-model")
        for operation in (
            "text_to_video",
            "image_to_video",
            "first_last_frame_to_video",
        )
    ],
]
_CAPABILITY_INDEX = {
    (capability.provider, capability.model_id, capability.operation): capability
    for capability in _STATIC_CAPABILITIES
}

# Plain image-to-video can mean reference guidance only.
# H3 and Muse can use the first ordered image for relay. Neither promises
# pixel-identical start or a native start/end pair.
_CATALOG_OPERATIONS: tuple[VideoOperation, ...] = (
    "text_to_video",
    "image_to_video",
    "first_last_frame_to_video",
)
for _model_id, _contract in VIDEO_CATALOG.items():
    for _operation in _CATALOG_OPERATIONS:
        if _model_id in (MUSE_VIDEO_MODEL, LUMEN_H3_STITCH) and _operation == "first_last_frame_to_video":
            continue
        _native_pair = (
            _operation == "first_last_frame_to_video"
            and "first-last-frame" in _contract["video_modes"]
        )
        _CAPABILITY_INDEX["newapi", _model_id, _operation] = _capability(
            _model_id,
            _operation,
            supports_start_frame=_native_pair
            or (
                _operation == "image_to_video"
                and "image-to-video" in _contract["video_modes"]
                and (
                    _model_id in (MUSE_VIDEO_MODEL, H3_VIDEO_MODEL, LUMEN_H3_STITCH)
                    or "first-last-frame" in _contract["video_modes"]
                )
            ),
            supports_end_frame=_native_pair,
            max_reference_images=_contract["video_image_limit"],
        )


def catalog_duration_configuration(
    provider: str,
    model_id: str,
) -> VideoModelDurationConfiguration | None:
    contract = VIDEO_CATALOG.get(model_id) if provider == "newapi" else None
    if contract is None:
        return None
    durations = contract["video_durations"]
    options = DurationRule()
    # Lumen uses a fixed planning default even though the gateway accepts
    # multiple durations. An explicit admin rule supersedes the default.
    if len(durations) > 1 and model_id != LUMEN_H3_STITCH:
        if durations == list(range(durations[0], durations[-1] + 1)):
            options = DurationRule(
                duration_mode="flexible",
                min_duration_seconds=durations[0],
                max_duration_seconds=durations[-1],
                step_duration_seconds=1,
            )
        else:
            options = DurationRule(
                duration_mode="supported_values", supported_duration_seconds=durations
            )
    # A read-only baseline. The first administrator edit supersedes version 1
    # through the same optimistic concurrency checks as a persisted setting.
    return VideoModelDurationConfiguration(
        provider=provider,
        model_id=model_id,
        call_duration_seconds=contract["video_default_seconds"],
        **options.model_dump(),
        version=1,
    )


def catalog_allows_duration(
    rule: DurationRule, duration: float, allowed: list[int]
) -> bool:
    if rule.duration_mode == "fixed":
        return duration in allowed
    if rule.duration_mode == "supported_values":
        return all(value in allowed for value in rule.supported_duration_seconds)
    low, high, step = (
        rule.min_duration_seconds,
        rule.max_duration_seconds,
        rule.step_duration_seconds,
    )
    if low not in allowed or high not in allowed or not step or not step.is_integer():
        return False
    return all(value in allowed for value in range(int(low), int(high) + 1, int(step)))


def video_model_profile_revision(
    configuration: VideoModelDurationConfiguration,
) -> str:
    payload = configuration.model_dump(exclude_defaults=True)
    if configuration.provider == "newapi" and configuration.model_id in VIDEO_CATALOG:
        payload["catalog"] = VIDEO_CATALOG[configuration.model_id]
    if configuration.provider == "newapi" and configuration.model_id in (H3_VIDEO_MODEL, H3_PER_CALL_MODEL, LUMEN_H3_STITCH):
        payload["ordered_reference_version"] = 1
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return f"video-model-duration-v{configuration.version}-{digest[:24]}"


def video_model_profile(
    model_id: str,
    operation: VideoOperation,
    *,
    provider: str = "newapi",
    db: Session | None = None,
    duration_configuration: VideoModelDurationConfiguration | None = None,
) -> VideoModelProfile:
    if db is not None:
        from server.app.video_model_settings.service import VideoModelDurationService

        duration_configuration = VideoModelDurationService(db).configuration(
            provider=provider,
            model_id=model_id,
        )
    capability = _CAPABILITY_INDEX.get((provider, model_id, operation))
    capability_values = (
        {}
        if capability is None
        else {
            "supports_start_frame": capability.supports_start_frame,
            "supports_end_frame": capability.supports_end_frame,
            "supports_extend": capability.supports_extend,
            "supports_sequential_beats": capability.supports_sequential_beats,
            "supports_multi_shot_prompt": capability.supports_multi_shot_prompt,
            "max_narrative_beats_per_unit": capability.max_narrative_beats_per_unit,
            "max_reference_images": capability.max_reference_images,
        }
    )
    source: ContractSource = "admin_configuration"
    if duration_configuration is None:
        duration_configuration = catalog_duration_configuration(provider, model_id)
        source = "provider_catalog"
    if duration_configuration is not None:
        if (
            duration_configuration.provider != provider
            or duration_configuration.model_id != model_id
            or not isfinite(duration_configuration.call_duration_seconds)
        ):
            raise ValueError(
                "duration configuration does not match the requested model"
            )
        rule = duration_configuration.operation_rules.get(
            operation, duration_configuration
        )
        if isinstance(rule, OperationRule):
            capability_values.update(
                rule.model_dump(
                    exclude={*DurationRule.model_fields, "call_duration_seconds"}
                )
            )
            capability_values["supports_sequential_beats"] = (
                rule.supports_multi_shot_prompt
            )
        contract = VIDEO_CATALOG.get(model_id) if provider == "newapi" else None
        if contract and (ceiling := contract["video_image_limit"]):
            capability_values["max_reference_images"] = min(
                capability_values.get("max_reference_images") or ceiling, ceiling
            )
        valid = contract is None or catalog_allows_duration(
            rule, rule.call_duration_seconds, contract["video_durations"]
        )
        # Leave invalid stored rules editable but never dispatch them.
        duration_fields = (
            rule.model_dump(include=set(DurationRule.model_fields))
            if valid
            else {"duration_mode": "unknown"}
        )
        return VideoModelProfile(
            provider=provider,
            model_id=model_id,
            operation=operation,
            **duration_fields,
            fixed_duration_seconds=rule.call_duration_seconds
            if valid and rule.duration_mode == "fixed"
            else None,
            contract_source=source,
            profile_revision=video_model_profile_revision(duration_configuration),
            duration_configuration_status="configured" if valid else "unconfigured",
            **capability_values,
        )
    return VideoModelProfile(
        provider=provider,
        model_id=model_id,
        operation=operation,
        duration_mode="unknown",
        contract_source="provider_catalog",
        profile_revision="provider-catalog-unknown-v1",
        duration_configuration_status="unconfigured",
        **capability_values,
    )


def model_profiles(
    model_ids: Iterable[str],
    *,
    provider: str = "newapi",
    db: Session | None = None,
) -> list[VideoModelProfile]:
    configurations: dict[tuple[str, str], VideoModelDurationConfiguration] = {}
    if db is not None:
        from server.app.video_model_settings.service import VideoModelDurationService

        configurations = VideoModelDurationService(db).configuration_map(
            provider=provider
        )
    result: list[VideoModelProfile] = []
    for model_id in model_ids:
        operations = [
            operation
            for (capability_provider, capability_model, operation) in _CAPABILITY_INDEX
            if capability_provider == provider and capability_model == model_id
        ]
        configuration = configurations.get((provider, model_id))
        if configuration and configuration.operation_rules:
            operations = list(
                set(operations or ["text_to_video"]).union(
                    configuration.operation_rules
                )
            )
        result.extend(
            video_model_profile(
                model_id,
                operation,
                provider=provider,
                duration_configuration=configuration,
            )
            for operation in sorted(operations or ["text_to_video"])
        )
    return result


def maximum_duration_seconds(profile: VideoModelProfile) -> float | None:
    if profile.duration_mode == "supported_values":
        return max(profile.supported_duration_seconds, default=None)
    if profile.duration_mode == "flexible":
        low, high, step = (
            profile.min_duration_seconds,
            profile.max_duration_seconds,
            profile.step_duration_seconds,
        )
        if low and high and step:
            return round(low + math.floor((high - low) / step + 1e-9) * step, 6)
        return high
    return profile.fixed_duration_seconds


def request_duration_seconds(
    profile: VideoModelProfile, desired: float | None
) -> float | None:
    maximum = maximum_duration_seconds(profile)
    if profile.duration_mode == "supported_values":
        return min(
            (
                d
                for d in profile.supported_duration_seconds
                if d + 1e-8 >= (desired or 0)
            ),
            default=maximum,
        )
    if profile.duration_mode == "flexible" and maximum:
        low = profile.min_duration_seconds or 0
        value = max(low, desired or 0)
        step = profile.step_duration_seconds
        if step:
            value = low + math.ceil((value - low) / step - 1e-9) * step
        return round(min(value, maximum), 6)
    return maximum


def operation_for_shot(shot: Mapping[str, Any]) -> VideoOperation:
    continuity = shot.get("continuity")
    value = continuity if isinstance(continuity, Mapping) else {}
    independent = independent_opening(shot)
    frame = value.get("first_frame")
    if independent and isinstance(frame, Mapping) and frame.get("source") == "inherited":
        frame = None
    first = _ready_frame(frame) or (
        not frame and bool(value.get("explicit_user_first_frame_asset_id"))
    )
    last = _ready_frame(value.get("last_frame"))
    regeneration = str(shot.get("status") or "") == "complete"
    if regeneration and first and last:
        return "first_last_frame_to_video"
    if first or (
        not independent
        and value.get("mode") == "carry"
        and value.get("inherit_previous_tail") is True
    ):
        return "image_to_video"
    return "text_to_video"


def _ready_frame(value: Any) -> bool:
    return (
        isinstance(value, Mapping)
        and value.get("status") == "ready"
        and bool(value.get("asset_id"))
    )


from server.app.generation_unit_planner import build_generation_plan  # noqa: F401
