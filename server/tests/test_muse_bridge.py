import json

import httpx
import pytest
from starlette.testclient import TestClient

from server.app.provider.muse_bridge import create_app, normalize_result


@pytest.mark.parametrize("state", ["processing", "failed", "completed"])
def test_error_shape_never_decides_terminal_status(state):
    value = dict(id="task_a", status=state, result={"url": "kept"}, error="视频周额度已耗尽 script")
    normalized = json.loads(normalize_result(json.dumps(value).encode(), "task_a"))
    assert normalized["status"] == state and normalized["result"] == value["result"]
    assert normalized["error"]["code"] == "weekly_quota_exhausted"
    assert "script" not in str(normalized)
    with pytest.raises(ValueError):
        normalize_result(json.dumps(value).encode(), "task_b")


def test_muse_contract(monkeypatch):
    monkeypatch.setenv("MUSE_ORIGIN", "https://upstream.invalid:123")
    seen = []

    async def send(client, request, **kwargs):
        assert request.url.host == "upstream.invalid"
        seen.append((request.method, request.url.path, await request.aread()))
        if request.method == "POST":
            return httpx.Response(400, json={"error": "too many references"})
        return httpx.Response(200, json={"id": "task_a", "status": "failed", "error": "failed"})

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with TestClient(create_app(), headers={"Authorization": "Bearer test"}) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/v1/videos/wrong").status_code == 404
        assert client.get("/v1/videos/task_a").json()["error"]["code"] == "provider_error"
        assert client.post("/v1/videos", content=b"abc").status_code == 400
    assert seen == [("GET", "/v1/videos/task_a", b""), ("POST", "/v1/videos", b"abc")]
