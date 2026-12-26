"""Internal adapter for New API's Muse-only channel. No task creation or retry loop."""

import json
import os
import re
from urllib.parse import urlsplit

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route


def normalize_result(body: bytes, task_id: str) -> bytes:
    """Normalize error shape only. Never infer failure from a transient last_error."""
    obj = json.loads(body)
    if not isinstance(obj, dict) or obj.get("id") != task_id:
        raise ValueError("unexpected task")
    error = obj.get("error")
    if isinstance(error, str):
        message = error
    elif isinstance(error, dict):
        message = error.get("message")
    elif error is None:
        return body
    else:
        raise ValueError("invalid error")
    # Some error strings echo the script. Keep diagnostics out of the public
    # task and refund log. Never overwrite progress, status or output URLs.
    detail = f"{message} {obj.get('last_error', '')}"
    if "周额度已耗尽" in detail or "weekly video generation limit" in detail:
        obj["error"] = {"message": "视频服务本周额度已用尽", "code": "weekly_quota_exhausted"}
    elif isinstance(error, str):
        obj["error"] = {"message": "视频供应商返回错误", "code": "provider_error"} if error else None
    elif error.get("code") is not None and not isinstance(error["code"], str):
        error["code"] = str(error["code"])
    else:
        return body
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


async def health(request):
    return Response("ok")


async def relay(request: Request):
    # Fixed origin, no open proxy, no environment proxy, no redirects, no retries.
    task_id = request.path_params.get("task_id")
    if task_id is not None and not re.fullmatch(r"task_[A-Za-z0-9_-]{1,190}", task_id):
        return Response(status_code=404)
    authorization = request.headers.get("authorization", "")
    if not authorization.startswith("Bearer "):
        return Response(status_code=401)
    headers = {"authorization": authorization, "accept-encoding": "identity"}
    for key in ("content-type", "content-length", "accept", "range"):
        if key in request.headers:
            headers[key] = request.headers[key]
    client = httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10), trust_env=False)
    upstream = None
    streaming = False
    try:
        req = client.build_request(
            request.method, request.app.state.origin + request.url.path,
            headers=headers, params=request.query_params,
            content=request.stream() if request.method == "POST" else None,
        )
        upstream = await client.send(req, stream=True)
        output_headers = {
            k: v for k, v in upstream.headers.items()
            if k in ("content-type", "content-range", "accept-ranges", "retry-after", "x-request-id")
        }
        if task_id and request.url.path.endswith("/content") and upstream.is_redirect:
            location = upstream.headers.get("location", "")
            if urlsplit(location).scheme != "https":
                return Response(status_code=502)
            output_headers["location"] = location
        if task_id and request.url.path.endswith("/" + task_id) and upstream.status_code == 200:
            buf = bytearray()
            async for chunk in upstream.aiter_bytes():
                if len(buf) + len(chunk) > 16 * 1024 * 1024:
                    return Response(status_code=502)
                buf.extend(chunk)
            return Response(normalize_result(bytes(buf), task_id), media_type="application/json")

        async def forward():
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()

        streaming = True
        return StreamingResponse(forward(), status_code=upstream.status_code, headers=output_headers)
    except (httpx.HTTPError, ValueError):
        return Response(status_code=502)
    finally:
        if not streaming:
            if upstream is not None:
                await upstream.aclose()
            await client.aclose()


def create_app():
    origin = os.environ["MUSE_ORIGIN"].rstrip("/")
    parts = urlsplit(origin)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.path or parts.query or parts.fragment:
        raise ValueError("expected a fixed HTTPS origin")
    app = Starlette(routes=[
        Route("/health", health),
        Route("/v1/videos", relay, methods=["POST"]),
        Route("/v1/videos/{task_id}", relay, methods=["GET"]),
        Route("/v1/videos/{task_id}/content", relay, methods=["GET"]),
    ])
    app.state.origin = origin
    return app
