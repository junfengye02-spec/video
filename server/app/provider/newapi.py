from __future__ import annotations

import ipaddress
import json
import os
import socket
import tempfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Literal, Mapping
from urllib.parse import quote as url_quote, urljoin, urlsplit

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from server.app.core.config import AppSettings


TokenKind = Literal["text", "image", "video"]
_MAX_CONTROL_RESPONSE_BYTES = 256 * 1024
_MAX_EXECUTION_RESPONSE_BYTES = 64 * 1024 * 1024
_DEFAULT_TIMEOUT_SECONDS = 30.0
_TEXT_EXECUTION_READ_TIMEOUT_SECONDS = 600.0
_IMAGE_EXECUTION_READ_TIMEOUT_SECONDS = 180.0
_VIDEO_EXECUTION_READ_TIMEOUT_SECONDS = 180.0
_IMAGE_DOWNLOAD_REDIRECT_LIMIT = 3
_IMAGE_DOWNLOAD_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_VIDEO_FALLBACK_STATUS_CODES = frozenset({500, 502, 503, 504})
_SSE_CONTENT_TYPE = "text/event-stream"


class NewApiError(RuntimeError):
    pass


class InvalidNewApiResponse(NewApiError):
    pass


class AmbiguousNewApiResult(InvalidNewApiResponse):
    pass


class QuoteStale(NewApiError):
    pass


class QuoteNotFound(NewApiError):
    pass


class ReceiptNotFound(NewApiError):
    pass


class ProviderTaskNotFound(NewApiError):
    pass


class NewApiRateLimited(NewApiError):
    pass


class NewApiCallError(NewApiError):
    pass


class NewApiQuoteUnavailable(NewApiCallError):
    """Temporary failure of a text quote, before the billable execution."""


class NewApiReadTimeout(NewApiCallError):
    """A read timeout is not evidence that a video submission failed."""


class CapabilityAliasUnavailable(NewApiCallError):
    pass


def _reject_duplicate_json_names(pairs: list[tuple[str, object]]) -> dict[str, object]:
    parsed: dict[str, object] = {}
    for name, value in pairs:
        if name in parsed:
            raise ValueError("duplicate JSON name")
        parsed[name] = value
    return parsed


def _reject_nonfinite_json_constant(constant: str) -> object:
    raise ValueError("non-finite JSON number")


def _load_unique_json(content: bytes) -> object:
    return json.loads(
        content,
        object_pairs_hook=_reject_duplicate_json_names,
        parse_constant=_reject_nonfinite_json_constant,
    )


def _validate_json_model(
    model_type: type[_StrictNewApiModel], content: bytes
) -> _StrictNewApiModel:
    _load_unique_json(content)
    return model_type.model_validate_json(content)


_RELAY_PATHS = frozenset(
    {
        "/v1/chat/completions",
        "/v1/responses",
        "/v1/images/generations",
        "/v1/videos",
    }
)
_CAPABILITY_PATHS = {
    "text": frozenset({"/v1/chat/completions", "/v1/responses"}),
    "image": frozenset({"/v1/images/generations"}),
    "video": frozenset({"/v1/videos"}),
}
_RELAY_FORMATS = {
    "/v1/chat/completions": "openai",
    "/v1/responses": "openai_responses",
    "/v1/images/generations": "openai_image",
    "/v1/videos": "task",
}


def _validate_relay_path(path: str) -> str:
    if type(path) is not str or path not in _RELAY_PATHS:
        raise ValueError("unsupported NewAPI relay path")
    return path


def _validate_capability_path(kind: TokenKind, path: str) -> None:
    if kind not in _CAPABILITY_PATHS or path not in _CAPABILITY_PATHS[kind]:
        raise ValueError("NewAPI request capability does not match relay path")


def _validate_task_id(task_id: object) -> str:
    if type(task_id) is not str or len(task_id) != 37 or not task_id.startswith("task_"):
        raise ValueError("invalid NewAPI task identifier")
    if any(not (character.isascii() and character.isalnum()) for character in task_id[5:]):
        raise ValueError("invalid NewAPI task identifier")
    return task_id


def _validate_request_id(request_id: object) -> str:
    if type(request_id) is not str or len(request_id) != 39:
        raise ValueError("invalid NewAPI request identifier")
    timestamp, suffix = request_id[:23], request_id[23:]
    if any(not (character.isascii() and character.isdigit()) for character in timestamp):
        raise ValueError("invalid NewAPI request identifier")
    if any(not (character.isascii() and character.isalnum()) for character in suffix):
        raise ValueError("invalid NewAPI request identifier")
    return request_id


@dataclass(frozen=True, slots=True)
class PreparedNewApiRequest:
    method: Literal["POST"]
    path: str
    content: bytes = field(repr=False)
    content_type: str
    model: str = field(init=False)

    def __post_init__(self) -> None:
        if self.method != "POST":
            raise ValueError("NewAPI relay requests must use POST")
        _validate_relay_path(self.path)
        if type(self.content) is not bytes:
            raise ValueError("NewAPI request content must be immutable bytes")
        if self.content_type != "application/json":
            raise ValueError("unsupported NewAPI request content type")
        payload = _load_unique_json(self.content)
        if type(payload) is not dict:
            raise ValueError("NewAPI request content must be a JSON object")
        model = payload.get("model")
        if type(model) is not str or not 1 <= len(model) <= 200:
            raise ValueError("NewAPI request model must be a nonempty string")
        object.__setattr__(self, "model", model)

    @classmethod
    def json(
        cls,
        method: Literal["POST"],
        path: str,
        body: Mapping[str, object],
    ) -> "PreparedNewApiRequest":
        return cls(
            method=method,
            path=_validate_relay_path(path),
            content=json.dumps(
                body,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8"),
            content_type="application/json",
        )


class _StrictNewApiModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        hide_input_in_errors=True,
    )


class UsageQuote(_StrictNewApiModel):
    quote_id: str = Field(
        min_length=35,
        max_length=35,
        pattern=r"^uq_[A-Za-z0-9]{32}$",
        repr=False,
        exclude=True,
    )
    status: Literal["quoted"]
    model: str = Field(min_length=1, max_length=200)
    fixed_group: str = Field(min_length=1, max_length=200)
    relay_format: str = Field(min_length=1, max_length=100)
    estimated_quota: int = Field(ge=0)
    quota_per_unit: Decimal = Field(gt=0)
    cost_currency: Literal["USD"]
    estimated_cost_amount_micro: int = Field(ge=0)
    pricing_version: str = Field(min_length=1, max_length=200)
    billing_fingerprint: str = Field(min_length=1, max_length=200)
    other_ratios: dict[str, Decimal]
    expires_at: int = Field(gt=0)

    @field_validator("quota_per_unit", mode="before")
    @classmethod
    def require_numeric_quota_per_unit(cls, value: object) -> object:
        if type(value) not in {int, float, Decimal}:
            raise ValueError("quota_per_unit must be a JSON number")
        return value if type(value) is Decimal else Decimal(str(value))

    @field_validator("other_ratios", mode="before")
    @classmethod
    def require_numeric_other_ratios(cls, value: object) -> object:
        if type(value) is not dict or any(
            type(ratio) not in {int, float, Decimal}
            for ratio in value.values()
        ):
            raise ValueError("other_ratios must contain JSON numbers")
        return {
            name: ratio if type(ratio) is Decimal else Decimal(str(ratio))
            for name, ratio in value.items()
        }

    @field_validator("other_ratios")
    @classmethod
    def validate_other_ratios(
        cls, ratios: dict[str, Decimal]
    ) -> dict[str, Decimal]:
        for name, value in ratios.items():
            if (
                not name
                or len(name) > 100
                or not value.is_finite()
                or value <= 0
            ):
                raise ValueError("invalid NewAPI quote ratio")
        return ratios


class UsageQuoteStatus(_StrictNewApiModel):
    quote_id: str = Field(
        min_length=35,
        max_length=35,
        pattern=r"^uq_[A-Za-z0-9]{32}$",
        repr=False,
        exclude=True,
    )
    status: Literal["quoted", "consuming", "accepted", "failed", "expired"]
    reference_type: Literal["request", "task"] | None = None
    reference_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$",
    )
    created_at: int = Field(ge=0)
    expires_at: int = Field(gt=0)
    consumed_at: int | None = Field(default=None, gt=0)
    updated_at: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_reference_state(self) -> "UsageQuoteStatus":
        if (self.reference_type is None) != (self.reference_id is None):
            raise ValueError("quote reference must be complete")
        if self.status in {"consuming", "accepted"} and self.reference_id is None:
            raise ValueError("consumed quote must expose its reference")
        if self.status in {"quoted", "expired"} and self.reference_id is not None:
            raise ValueError("unconsumed quote cannot expose a reference")
        if self.reference_type == "task":
            _validate_task_id(self.reference_id)
        elif self.reference_type == "request":
            _validate_request_id(self.reference_id)
        return self


class UsageReceipt(_StrictNewApiModel):
    reference_type: Literal["request", "task"]
    reference_id: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$",
    )
    status: Literal[
        "pending",
        "settled",
        "refunded",
        "refund_pending",
        "not_chargeable",
    ]
    model: str = Field(max_length=200)
    quota: int = Field(ge=0)
    refunded_quota: int = Field(ge=0)
    quota_per_unit: Decimal = Field(ge=0)
    pricing_version: str = Field(max_length=200)
    cost_currency: Literal["USD"]
    cost_amount_micro: int = Field(ge=0)
    settled_at: int | None = Field(default=None, ge=0)

    @field_validator("quota_per_unit", mode="before")
    @classmethod
    def require_numeric_quota_per_unit(cls, value: object) -> object:
        if type(value) not in {int, float, Decimal}:
            raise ValueError("quota_per_unit must be a JSON number")
        return value if type(value) is Decimal else Decimal(str(value))

    @model_validator(mode="after")
    def validate_reference(self) -> "UsageReceipt":
        if self.reference_type == "task":
            _validate_task_id(self.reference_id)
        else:
            _validate_request_id(self.reference_id)
        return self


class _VideoTaskError(_StrictNewApiModel):
    message: str = Field(min_length=1, max_length=500)
    code: str = Field(min_length=1, max_length=100)


class VideoTaskStatus(_StrictNewApiModel):
    id: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$",
    )
    task_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$",
    )
    object: Literal["video"] | None = None
    model: str | None = Field(default=None, max_length=200)
    status: Literal["queued", "in_progress", "completed", "failed", "unknown"]
    progress: int | None = Field(default=None, ge=0, le=100)
    created_at: int | None = Field(default=None, ge=0)
    completed_at: int | None = Field(default=None, ge=0)
    expires_at: int | None = Field(default=None, ge=0)
    seconds: str | None = Field(default=None, max_length=50)
    size: str | None = Field(default=None, max_length=50)
    remixed_from_video_id: str | None = Field(default=None, max_length=200)
    error: _VideoTaskError | None = None
    metadata: dict[str, Any] | None = Field(
        default=None,
        repr=False,
        exclude=True,
    )
    url: str | None = Field(default=None, max_length=2048, repr=False, exclude=True)
    video_url: str | None = Field(
        default=None,
        max_length=2048,
        repr=False,
        exclude=True,
    )
    image_url: str | None = Field(
        default=None,
        max_length=2048,
        repr=False,
        exclude=True,
    )

    @field_validator("progress", mode="before")
    @classmethod
    def optional_progress(cls, value: object) -> int | None:
        # Progress is advisory. A malformed percentage must not hide a terminal status.
        if isinstance(value, str):
            raw = value.strip().removesuffix("%").strip()
            if not raw.isascii() or not raw.replace(".", "", 1).isdigit():
                return None
            value = float(raw)
        if type(value) in (int, float) and 0 <= value <= 100:
            return int(value)
        return None

    @field_validator("id", "task_id")
    @classmethod
    def validate_task_identifiers(cls, value: str | None) -> str | None:
        return None if value is None else _validate_task_id(value)

    @model_validator(mode="after")
    def validate_legacy_task_id(self) -> "VideoTaskStatus":
        if self.task_id is not None and self.task_id != self.id:
            raise ValueError("video task identifiers do not match")
        return self


@dataclass(frozen=True, slots=True)
class TokenScopedQuote:
    token_alias: str
    quote: UsageQuote


@dataclass(frozen=True, slots=True)
class QuotedExecutionResult:
    reference_type: Literal["request", "task"]
    reference_id: str
    response: httpx.Response = field(repr=False)


def _validate_quote_id(quote_id: str) -> str:
    if (
        type(quote_id) is not str
        or len(quote_id) != 35
        or not quote_id.startswith("uq_")
        or not quote_id[3:].isalnum()
        or not quote_id[3:].isascii()
    ):
        raise ValueError("invalid NewAPI quote identifier")
    return quote_id


def _has_quote_stale_contract(response: httpx.Response, *, video: bool = False) -> bool:
    try:
        payload = _load_unique_json(response.content)
    except Exception:
        return False
    # New API's video task controller serializes TaskError directly.
    # Execution still checks the original quote is unconsumed before replacing it.
    if video and payload == {"code": "quote_stale", "message": "usage quote is stale", "data": None}:
        return True
    if type(payload) is not dict or set(payload) != {"error"}:
        return False
    error = payload["error"]
    if type(error) is not dict or not set(error).issubset(
        {"code", "message", "type"}
    ):
        return False
    if error.get("code") != "quote_stale":
        return False
    if "message" in error and type(error["message"]) is not str:
        return False
    if "type" in error and error["type"] != "new_api_error":
        return False
    return True


def _has_task_not_found_contract(response: httpx.Response) -> bool:
    try:
        payload = _load_unique_json(response.content)
    except Exception:
        return False
    return payload == {
        "code": "task_not_exist",
        "message": "task_not_exist",
        "data": None,
    }


def _normalize_text_stream(content: bytes) -> bytes:
    """Convert an OpenAI chat-completion SSE body into the normal JSON envelope.

    The provider relay may stream long planning responses even though the rest of
    the billing pipeline expects a completed JSON response. Keeping this
    conversion here preserves the existing quote/receipt contract and prevents
    callers from having to understand provider-specific SSE framing.
    """
    fragments: list[str] = []
    finish_reason = None
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(b":"):
            continue
        if not line.startswith(b"data:"):
            continue
        payload = line[5:].strip()
        if payload == b"[DONE]":
            continue
        try:
            event = _load_unique_json(payload)
        except Exception:
            raise InvalidNewApiResponse("invalid NewAPI response") from None
        if not isinstance(event, dict):
            raise InvalidNewApiResponse("invalid NewAPI response")
        if "error" in event:
            raise NewApiCallError("NewAPI request failed")
        choices = event.get("choices")
        if not isinstance(choices, list):
            continue
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            reason = choice.get("finish_reason")
            if reason in ("stop", "length", "content_filter", "tool_calls", "function_call"):
                finish_reason = reason
            delta = choice.get("delta")
            if isinstance(delta, dict):
                value = delta.get("content")
            else:
                message = choice.get("message")
                value = message.get("content") if isinstance(message, dict) else None
            if isinstance(value, str):
                fragments.append(value)
            elif isinstance(value, list):
                for part in value:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        fragments.append(part["text"])

    if not fragments:
        raise InvalidNewApiResponse("invalid NewAPI response")
    result: dict[str, Any] = {"message": {"content": "".join(fragments)}}
    if finish_reason is not None:
        result["finish_reason"] = finish_reason
    return json.dumps(
        {"choices": [result]},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


class _TextStreamDeltaReader:
    def __init__(self, callback: Callable[[str], None]) -> None:
        self._callback = callback
        self._buffer = bytearray()

    def feed(self, chunk: bytes) -> None:
        self._buffer.extend(chunk)
        while True:
            newline = self._buffer.find(b"\n")
            if newline < 0:
                return
            line = bytes(self._buffer[:newline]).rstrip(b"\r")
            del self._buffer[: newline + 1]
            self._emit_line(line)

    def finish(self) -> None:
        if self._buffer:
            self._emit_line(bytes(self._buffer).rstrip(b"\r"))
            self._buffer.clear()

    def _emit_line(self, raw_line: bytes) -> None:
        line = raw_line.strip()
        if not line.startswith(b"data:"):
            return
        payload = line[5:].strip()
        if not payload or payload == b"[DONE]":
            return
        try:
            event = _load_unique_json(payload)
        except Exception:
            return
        if not isinstance(event, dict):
            return
        choices = event.get("choices")
        if not isinstance(choices, list):
            return
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta")
            value = delta.get("content") if isinstance(delta, dict) else None
            if isinstance(value, str) and value:
                self._callback(value)
            elif isinstance(value, list):
                for part in value:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        self._callback(part["text"])


def _is_text_event_stream(headers: Mapping[str, str]) -> bool:
    content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    return content_type == _SSE_CONTENT_TYPE


class NewApiClient:
    def __init__(
        self,
        settings: AppSettings,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = settings.newapi_base_url
        self._keyrings = {
            "text": settings.newapi_text_token_keys,
            "image": settings.newapi_image_token_keys,
            "video": settings.newapi_video_token_keys,
        }
        self._current_aliases = {
            "text": settings.newapi_text_current_token_alias,
            "image": settings.newapi_image_current_token_alias,
            "video": settings.newapi_video_current_token_alias,
        }
        self._max_video_bytes = settings.billing_max_video_bytes
        self._video_download_host = settings.newapi_video_download_host
        self._client = httpx.Client(
            timeout=_DEFAULT_TIMEOUT_SECONDS,
            transport=transport,
            trust_env=False,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "NewApiClient":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def list_models(
        self,
        kind: TokenKind,
        token_alias: str | None = None,
    ) -> list[str]:
        alias = self._current_aliases[kind] if token_alias is None else token_alias
        if alias is None:
            raise NewApiCallError("NewAPI capability is not configured")
        response = self._get_raw(
            kind,
            alias,
            "/v1/models",
            NewApiCallError,
        )
        try:
            payload = _load_unique_json(response.content)
        except Exception:
            raise InvalidNewApiResponse("invalid NewAPI response") from None
        if type(payload) is not dict or type(payload.get("data")) is not list:
            raise InvalidNewApiResponse("invalid NewAPI response")

        model_ids: set[str] = set()
        for item in payload["data"]:
            if type(item) is not dict:
                raise InvalidNewApiResponse("invalid NewAPI response")
            model_id = item.get("id")
            if (
                type(model_id) is not str
                or not 1 <= len(model_id) <= 200
                or model_id != model_id.strip()
                or any(ord(character) < 32 for character in model_id)
            ):
                raise InvalidNewApiResponse("invalid NewAPI response")
            model_ids.add(model_id)
        return sorted(model_ids, key=lambda value: (value.casefold(), value))

    def quote(
        self,
        kind: TokenKind,
        request: PreparedNewApiRequest,
        token_alias: str | None = None,
    ) -> TokenScopedQuote:
        _validate_capability_path(kind, request.path)
        alias = (
            self._current_aliases[kind]
            if token_alias is None
            else token_alias
        )
        response = self._send_raw(
            kind,
            alias,
            request,
            {"X-OneAPI-Quote-Only": "1"},
            max_bytes=_MAX_CONTROL_RESPONSE_BYTES,
            ambiguous_on_invalid_success=False,
        )
        try:
            quote = _validate_json_model(UsageQuote, response.content)
        except Exception:
            raise InvalidNewApiResponse("invalid NewAPI response") from None
        if (
            quote.relay_format != _RELAY_FORMATS[request.path]
            or quote.model != request.model
        ):
            raise InvalidNewApiResponse("invalid NewAPI response")
        return TokenScopedQuote(token_alias=alias, quote=quote)

    def execute_quoted(
        self,
        kind: TokenKind,
        token_alias: str,
        request: PreparedNewApiRequest,
        quote_id: str,
        stream_callback: Callable[[str], None] | None = None,
    ) -> QuotedExecutionResult:
        _validate_capability_path(kind, request.path)
        response = self._send_raw(
            kind,
            token_alias,
            request,
            {"X-OneAPI-Usage-Quote": _validate_quote_id(quote_id)},
            max_bytes=_MAX_EXECUTION_RESPONSE_BYTES,
            ambiguous_on_invalid_success=True,
            stream_callback=stream_callback,
        )
        try:
            if kind == "video":
                payload = _load_unique_json(response.content)
                if type(payload) is not dict:
                    raise ValueError("invalid video response")
                reference_type = "task"
                reference_id = _validate_task_id(payload.get("id"))
            else:
                reference_type = "request"
                reference_id = _validate_request_id(
                    response.headers.get("X-Oneapi-Request-Id")
                )
        except Exception:
            raise AmbiguousNewApiResult("ambiguous NewAPI result") from None
        return QuotedExecutionResult(reference_type, reference_id, response)

    def get_quote_status(
        self,
        kind: TokenKind,
        token_alias: str,
        quote_id: str,
    ) -> UsageQuoteStatus:
        expected_quote_id = _validate_quote_id(quote_id)
        status = self._get_model(
            kind,
            token_alias,
            f"/api/usage/quote/{url_quote(expected_quote_id, safe='')}",
            UsageQuoteStatus,
            QuoteNotFound,
        )
        if status.quote_id != expected_quote_id:
            raise InvalidNewApiResponse("invalid NewAPI response")
        expected_reference_type = "task" if kind == "video" else "request"
        if (
            status.reference_type is not None
            and status.reference_type != expected_reference_type
        ):
            raise InvalidNewApiResponse("invalid NewAPI response")
        return status

    def get_task_receipt(
        self,
        kind: TokenKind,
        token_alias: str,
        task_id: str,
    ) -> UsageReceipt:
        if kind != "video":
            raise ValueError("NewAPI receipt capability does not match reference type")
        expected_task_id = _validate_task_id(task_id)
        receipt = self._get_model(
            kind,
            token_alias,
            f"/api/usage/receipt/task/{url_quote(expected_task_id, safe='')}",
            UsageReceipt,
            ReceiptNotFound,
        )
        if (
            receipt.reference_type != "task"
            or receipt.reference_id != expected_task_id
        ):
            raise InvalidNewApiResponse("invalid NewAPI response")
        return receipt

    def get_request_receipt(
        self,
        kind: TokenKind,
        token_alias: str,
        request_id: str,
    ) -> UsageReceipt:
        if kind not in {"text", "image"}:
            raise ValueError("NewAPI receipt capability does not match reference type")
        expected_request_id = _validate_request_id(request_id)
        receipt = self._get_model(
            kind,
            token_alias,
            f"/api/usage/receipt/request/{url_quote(expected_request_id, safe='')}",
            UsageReceipt,
            ReceiptNotFound,
        )
        if (
            receipt.reference_type != "request"
            or receipt.reference_id != expected_request_id
        ):
            raise InvalidNewApiResponse("invalid NewAPI response")
        return receipt

    def get_rejected_video_request_receipt(
        self, token_alias: str, request_id: str
    ) -> UsageReceipt:
        """Audit only: require a terminal zero-cost video rejection receipt."""
        expected = _validate_request_id(request_id)
        receipt = self._get_model(
            "video",
            token_alias,
            f"/api/usage/receipt/request/{url_quote(expected, safe='')}",
            UsageReceipt,
            ReceiptNotFound,
        )
        if (
            receipt.reference_type != "request"
            or receipt.reference_id != expected
            or receipt.status != "not_chargeable"
            or receipt.quota != 0
            or receipt.refunded_quota != 0
            or receipt.cost_amount_micro != 0
            or not receipt.settled_at
            or not receipt.model
            or not receipt.pricing_version
            or receipt.quota_per_unit <= 0
        ):
            raise InvalidNewApiResponse("invalid NewAPI rejection receipt")
        return receipt

    def get_video_task(
        self,
        token_alias: str,
        task_id: str,
    ) -> VideoTaskStatus:
        expected_task_id = _validate_task_id(task_id)
        response = self._get_raw(
            "video",
            token_alias,
            f"/v1/videos/{url_quote(expected_task_id, safe='')}",
            ProviderTaskNotFound,
            allow_task_not_found_400=True,
        )
        try:
            payload = _load_unique_json(response.content)
            if isinstance(payload, dict) and isinstance(payload.get("error"), str):
                # Normalize at the transport boundary. Never retain echoed scripts.
                payload["error"] = (
                    {"code": "provider_error", "message": "视频服务返回错误"}
                    if payload["error"].strip() else None
                )
            status = VideoTaskStatus.model_validate(payload)
        except Exception:
            raise InvalidNewApiResponse("invalid NewAPI response") from None
        if status.id != expected_task_id:
            raise InvalidNewApiResponse("invalid NewAPI response")
        return status

    def download_image_content(self, url: str, *, max_bytes: int) -> bytes:
        if type(max_bytes) is not int or max_bytes <= 0:
            raise ValueError("image download limit must be positive")

        current_url = url
        for redirect_count in range(_IMAGE_DOWNLOAD_REDIRECT_LIMIT + 1):
            validated_url = self._validated_image_download_url(current_url)
            response: httpx.Response | None = None
            try:
                request = self._client.build_request(
                    "GET",
                    validated_url,
                    headers={
                        "Accept": "image/png,image/jpeg,image/webp",
                        "Accept-Encoding": "identity",
                    },
                )
                response = self._client.send(request, stream=True)
                if response.status_code in _IMAGE_DOWNLOAD_REDIRECT_STATUSES:
                    if redirect_count >= _IMAGE_DOWNLOAD_REDIRECT_LIMIT:
                        raise InvalidNewApiResponse("invalid image download response")
                    location = response.headers.get("Location")
                    if type(location) is not str or not location:
                        raise InvalidNewApiResponse("invalid image download response")
                    current_url = urljoin(validated_url, location)
                    continue
                if response.status_code == 429:
                    raise NewApiRateLimited("image download rate limited")
                if response.status_code != 200:
                    raise NewApiCallError("image download failed")

                content_length = response.headers.get("Content-Length")
                if content_length is not None:
                    try:
                        if int(content_length) > max_bytes:
                            raise InvalidNewApiResponse(
                                "invalid image download response"
                            )
                    except ValueError:
                        pass

                content = bytearray()
                for chunk in response.iter_bytes():
                    if len(content) + len(chunk) > max_bytes:
                        raise InvalidNewApiResponse("invalid image download response")
                    content.extend(chunk)
                if not content:
                    raise InvalidNewApiResponse("invalid image download response")
                return bytes(content)
            except NewApiError:
                raise
            except httpx.TransportError:
                raise NewApiCallError("image download failed") from None
            finally:
                if response is not None:
                    response.close()

        raise InvalidNewApiResponse("invalid image download response")

    @staticmethod
    def _validated_image_download_url(value: str) -> str:
        if type(value) is not str or not value or len(value) > 8192:
            raise InvalidNewApiResponse("unsafe image download URL")
        if any(ord(character) < 32 for character in value):
            raise InvalidNewApiResponse("unsafe image download URL")
        try:
            parsed = urlsplit(value)
            port = parsed.port
        except ValueError:
            raise InvalidNewApiResponse("unsafe image download URL") from None
        hostname = parsed.hostname
        if (
            parsed.scheme.lower() != "https"
            or hostname is None
            or parsed.username is not None
            or parsed.password is not None
            or port not in {None, 443}
            or not parsed.path.startswith("/")
            or "\\" in parsed.netloc
        ):
            raise InvalidNewApiResponse("unsafe image download URL")

        try:
            addresses = {ipaddress.ip_address(hostname)}
        except ValueError:
            try:
                resolved = socket.getaddrinfo(
                    hostname,
                    443,
                    type=socket.SOCK_STREAM,
                )
                addresses = {
                    ipaddress.ip_address(address[4][0].split("%", 1)[0])
                    for address in resolved
                }
            except (OSError, ValueError):
                raise InvalidNewApiResponse("unsafe image download URL") from None
        if not addresses or any(not address.is_global for address in addresses):
            raise InvalidNewApiResponse("unsafe image download URL")
        return value

    def download_video_content(
        self,
        token_alias: str,
        task_id: str,
        destination: Path,
        *,
        fallback_url: str | None = None,
        progress_callback: Callable[[], None] | None = None,
    ) -> None:
        expected_task_id = _validate_task_id(task_id)
        token = self._keyrings["video"].get(token_alias)
        if token is None:
            raise CapabilityAliasUnavailable(
                "NewAPI capability token is unavailable"
            )
        destination = Path(destination)
        if not destination.name or not destination.parent.is_dir():
            raise ValueError("video destination directory is invalid")

        response: httpx.Response | None = None
        temporary_path: Path | None = None
        try:
            provider_request = self._client.build_request(
                "GET",
                (
                    self._base_url
                    + f"/v1/videos/{url_quote(expected_task_id, safe='')}/content"
                ),
                headers={"Authorization": f"Bearer {token.get_secret_value()}"},
            )
            response = self._client.send(provider_request, stream=True)
        except httpx.TimeoutException:
            raise NewApiReadTimeout("NewAPI read timed out") from None
        except httpx.TransportError:
            raise NewApiCallError("NewAPI read failed") from None

        try:
            if response.status_code in _VIDEO_FALLBACK_STATUS_CODES:
                validated_fallback = self._validated_video_fallback_url(fallback_url)
                if validated_fallback is not None:
                    response.close()
                    response = None
                    try:
                        fallback_request = self._client.build_request(
                            "GET",
                            validated_fallback,
                        )
                        response = self._client.send(fallback_request, stream=True)
                    except httpx.TransportError:
                        raise NewApiCallError("NewAPI read failed") from None
            if response.status_code == 404:
                raise ProviderTaskNotFound("NewAPI resource was not found")
            if response.status_code == 429:
                raise NewApiRateLimited("NewAPI rate limited")
            if response.status_code != 200:
                raise NewApiCallError("NewAPI request failed")

            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=destination.parent,
                    prefix=f".{destination.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as temporary:
                    temporary_path = Path(temporary.name)
                    written = 0
                    for chunk in response.iter_bytes():
                        if written + len(chunk) > self._max_video_bytes:
                            raise InvalidNewApiResponse("invalid NewAPI response")
                        temporary.write(chunk)
                        written += len(chunk)
                        if progress_callback is not None:
                            progress_callback()
                    temporary.flush()
                    os.fsync(temporary.fileno())
                os.replace(temporary_path, destination)
                temporary_path = None
                if progress_callback is not None:
                    progress_callback()
            except NewApiError:
                raise
            except httpx.TimeoutException:
                raise NewApiReadTimeout("NewAPI read timed out") from None
            except httpx.TransportError:
                raise NewApiCallError("NewAPI read failed") from None
            except OSError:
                raise NewApiCallError("video content staging failed") from None
        finally:
            if response is not None:
                response.close()
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def _validated_video_fallback_url(self, value: str | None) -> str | None:
        if self._video_download_host is None or type(value) is not str:
            return None
        try:
            parsed = urlsplit(value)
            port = parsed.port
        except ValueError:
            return None
        if (
            parsed.scheme != "https"
            or parsed.hostname != self._video_download_host
            or parsed.username is not None
            or parsed.password is not None
            or port not in {None, 443}
            or not parsed.path.startswith("/")
            or not parsed.path.lower().endswith(".mp4")
            or parsed.query
            or parsed.fragment
            or any(ord(character) < 32 for character in value)
        ):
            return None
        return value

    def _get_model(
        self,
        kind: TokenKind,
        token_alias: str,
        path: str,
        model_type: type[_StrictNewApiModel],
        not_found: type[NewApiError],
    ) -> _StrictNewApiModel:
        response = self._get_raw(kind, token_alias, path, not_found)
        try:
            return _validate_json_model(model_type, response.content)
        except Exception:
            raise InvalidNewApiResponse("invalid NewAPI response") from None

    def _get_raw(
        self,
        kind: TokenKind,
        token_alias: str,
        path: str,
        not_found: type[NewApiError],
        *,
        allow_task_not_found_400: bool = False,
    ) -> httpx.Response:
        token = self._keyrings.get(kind, {}).get(token_alias)
        if token is None:
            raise CapabilityAliasUnavailable(
                "NewAPI capability token is unavailable"
            )
        response: httpx.Response | None = None
        try:
            provider_request = self._client.build_request(
                "GET",
                self._base_url + path,
                headers={"Authorization": f"Bearer {token.get_secret_value()}"},
            )
            response = self._client.send(provider_request, stream=True)
        except httpx.TimeoutException:
            raise NewApiReadTimeout("NewAPI read timed out") from None
        except httpx.TransportError:
            raise NewApiCallError("NewAPI read failed") from None

        try:
            if response.status_code == 404:
                raise not_found("NewAPI resource was not found")
            if response.status_code == 429:
                raise NewApiRateLimited("NewAPI rate limited")
            if response.status_code != 200 and not (
                allow_task_not_found_400 and response.status_code == 400
            ):
                raise NewApiCallError("NewAPI request failed")
            content = bytearray()
            try:
                for chunk in response.iter_bytes():
                    if len(content) + len(chunk) > _MAX_CONTROL_RESPONSE_BYTES:
                        raise InvalidNewApiResponse("invalid NewAPI response")
                    content.extend(chunk)
            except NewApiError:
                raise
            except httpx.TimeoutException:
                raise NewApiReadTimeout("NewAPI read timed out") from None
            except httpx.TransportError:
                raise NewApiCallError("NewAPI read failed") from None
            safe_headers = {
                name: value
                for name, value in response.headers.items()
                if name.lower()
                not in {"content-encoding", "content-length", "transfer-encoding"}
            }
            bounded = httpx.Response(
                response.status_code,
                headers=safe_headers,
                content=bytes(content),
            )
            if bounded.status_code == 400:
                if _has_task_not_found_contract(bounded):
                    raise ProviderTaskNotFound("NewAPI resource was not found")
                raise NewApiCallError("NewAPI request failed")
            return bounded
        finally:
            response.close()

    def _send_raw(
        self,
        kind: TokenKind,
        token_alias: str | None,
        request: PreparedNewApiRequest,
        control_headers: Mapping[str, str],
        *,
        max_bytes: int,
        ambiguous_on_invalid_success: bool,
        stream_callback: Callable[[str], None] | None = None,
    ) -> httpx.Response:
        if token_alias is None:
            raise NewApiCallError("NewAPI capability is not configured")
        token = self._keyrings[kind].get(token_alias)
        if token is None:
            raise CapabilityAliasUnavailable(
                "NewAPI capability token is unavailable"
            )
        text_quote = kind == "text" and control_headers.get("X-OneAPI-Quote-Only") == "1"
        response: httpx.Response | None = None
        try:
            request_options: dict[str, Any] = {}
            if "X-OneAPI-Usage-Quote" in control_headers:
                read_timeout = {
                    "text": _TEXT_EXECUTION_READ_TIMEOUT_SECONDS,
                    "image": _IMAGE_EXECUTION_READ_TIMEOUT_SECONDS,
                    "video": _VIDEO_EXECUTION_READ_TIMEOUT_SECONDS,
                }[kind]
                request_options["timeout"] = httpx.Timeout(
                    _DEFAULT_TIMEOUT_SECONDS,
                    read=read_timeout,
                )
            provider_request = self._client.build_request(
                request.method,
                self._base_url + request.path,
                content=request.content,
                headers={
                    "Authorization": f"Bearer {token.get_secret_value()}",
                    "Content-Type": request.content_type,
                    **control_headers,
                },
                **request_options,
            )
            response = self._client.send(provider_request, stream=True)
        except httpx.TransportError as exc:
            if text_quote and isinstance(exc, (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError)):
                raise NewApiQuoteUnavailable("Text quote temporarily unavailable") from None
            if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
                raise NewApiCallError("NewAPI connection failed") from None
            raise AmbiguousNewApiResult("ambiguous NewAPI result") from None

        try:
            if response.status_code == 429:
                raise NewApiRateLimited("NewAPI rate limited")
            if text_quote and response.status_code in {408, 500, 502, 503, 504}:
                raise NewApiQuoteUnavailable("Text quote temporarily unavailable")
            if response.status_code not in {200, 409}:
                raise NewApiCallError("NewAPI request failed")

            content = bytearray()
            stream_reader = (
                _TextStreamDeltaReader(stream_callback)
                if kind == "text"
                and stream_callback is not None
                and _is_text_event_stream(response.headers)
                else None
            )
            response_max_bytes = (
                max_bytes
                if response.status_code == 200
                else min(max_bytes, _MAX_CONTROL_RESPONSE_BYTES)
            )
            try:
                for chunk in response.iter_bytes():
                    if len(content) + len(chunk) > response_max_bytes:
                        if response.status_code != 200:
                            raise NewApiCallError("NewAPI request failed")
                        if ambiguous_on_invalid_success and response.status_code == 200:
                            raise AmbiguousNewApiResult(
                                "ambiguous NewAPI result"
                            )
                        raise InvalidNewApiResponse("invalid NewAPI response")
                    content.extend(chunk)
                    if stream_reader is not None:
                        stream_reader.feed(chunk)
                if stream_reader is not None:
                    stream_reader.finish()
            except NewApiError:
                raise
            except httpx.TransportError:
                if text_quote and response.status_code == 200:
                    raise NewApiQuoteUnavailable("Text quote temporarily unavailable") from None
                if response.status_code == 200:
                    raise AmbiguousNewApiResult(
                        "ambiguous NewAPI result"
                    ) from None
                raise NewApiCallError("NewAPI request failed") from None

            safe_headers = {
                name: value
                for name, value in response.headers.items()
                if name.lower()
                not in {"content-encoding", "content-length", "transfer-encoding"}
            }
            bounded = httpx.Response(
                response.status_code,
                headers=safe_headers,
                content=bytes(content),
            )
            if (
                bounded.status_code == 200
                and kind == "text"
                and _is_text_event_stream(bounded.headers)
            ):
                try:
                    normalized_content = _normalize_text_stream(bounded.content)
                except InvalidNewApiResponse:
                    if ambiguous_on_invalid_success:
                        raise AmbiguousNewApiResult(
                            "ambiguous NewAPI result"
                        ) from None
                    raise
                normalized_headers = dict(safe_headers)
                normalized_headers["content-type"] = "application/json"
                bounded = httpx.Response(
                    bounded.status_code,
                    headers=normalized_headers,
                    content=normalized_content,
                )
            if bounded.status_code == 409:
                if _has_quote_stale_contract(bounded, video=kind == "video"):
                    raise QuoteStale("NewAPI quote is stale")
                raise NewApiCallError("NewAPI request failed")
            return bounded
        finally:
            response.close()
