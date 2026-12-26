import json
import time
import uuid
from dataclasses import replace
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from server.app.billing.models import CostReceipt, GenerationJob
from server.app.projects import asset_retry
from server.tests import test_api
from server.tests.test_episode_runs import payload
from server.tests.test_generation_units import _v2_app


@pytest.mark.parametrize("settled", [True, False])
def test_retry_only_missing_image_preserves_receipts_and_drafts(tmp_path, monkeypatch, settled):
    app = _v2_app(tmp_path)
    # SQLite has no row locks for concurrent wallet captures.
    app.state.task_worker.max_concurrency = 1
    sample = test_api._fake_storyboard_result()
    sample["storyboard"]["shots"] = sample["storyboard"]["shots"][:1]
    sample["storyboard"]["shots"][0].update(
        scene_id="one", source_paragraphs=[1], recommended_duration_seconds=4,
        duration_range_seconds=[4, 4],
    )
    monkeypatch.setattr(test_api, "_fake_storyboard_result", lambda: sample)
    monkeypatch.setattr(asset_retry, "_BACKOFF_SECONDS", (0, 0, 0))
    api = app.state.fake_newapi
    upstream = api.execute_quoted
    calls = []
    missing = []

    def execute(kind, alias, request, quote):
        assert kind in {"image", "text"}
        result = upstream(kind, alias, request, quote)
        if kind != "image":
            return result
        prompt = json.loads(request.content)["prompt"]
        calls.append(prompt)
        if prompt == calls[0] and len(missing) < (1 if settled else 4):
            missing.append(prompt)
            return replace(result, response=httpx.Response(200, json={"data": []}))
        images = result.response.json()["data"]
        return replace(result, response=httpx.Response(200, json={"data": images * 2}))

    api.execute_quoted = execute
    with TestClient(app) as client:
        started = client.post("/api/episode-runs", json=payload(
            auto=True, review_requests=True, references=True,
            episodes=[{"title":"夜车","script":"站台。"}, {"title":"下集","script":"车站。","selected":False}],
        ))
        url = "/api/episode-runs/" + started.json()["id"]

        def wait():
            # Simulate the asynchronous receipt worker, with no real upstream.
            for _ in range(260):
                with app.state.task_worker.session_factory() as db:
                    for job in db.scalars(select(GenerationJob).where(
                        GenerationJob.capability == "image",
                        GenerationJob.status == "provider_result_missing_no_charge",
                        ~select(CostReceipt.id).where(CostReceipt.job_id == GenerationJob.id).exists(),
                    )):
                        db.add(CostReceipt(
                            id=uuid.uuid4().hex, job_id=job.id, model=job.model,
                            reference_id=job.provider_reference_id, reference_type="request",
                            status="settled" if settled else "not_chargeable",
                            cost_amount_micro=1800 if settled else 0, quota=900 if settled else 0,
                            refunded_quota=0, cost_currency="USD", quota_per_unit=job.quote_quota_per_unit,
                            settled_at=datetime.now(timezone.utc),
                            pricing_version=job.quote_pricing_version, raw_canonical_json="{}", raw_sha256="a"*64,
                        ))
                    db.commit()
                data = client.get(url).json()
                if data["status"] != "running":
                    return data
                time.sleep(.1)
            pytest.fail(str(data["episodes"][0]))

        data = wait()
        first, draft = data["episodes"]
        assert data["status"] == "attention" and first["stage"] == "images", first
        assert draft["stage"] == "draft" and len(missing) == (1 if settled else 4)
        assert first["total"] > 1 and first["completed"] == first["total"] - 1
        assert len(first["asset_failures"]) == 1
        assert first["asset_failures"][0]["label"] in first["error"]
        if settled:
            assert "已由供应商结算" in first["error"]
        retry = url + "/episodes/" + first["project_id"] + "/retry-assets"
        before = list(calls)
        assert client.post(retry, json={"retry_key":"f"*64}).status_code == 409
        body = {"retry_key": first["asset_retry_key"]}
        result = client.post(retry, json=body)
        assert result.status_code == 202, result.text
        assert client.post(retry, json=body).status_code == 409
        final = wait()
        assert final["status"] == "requests", final
        assert final["episodes"][1]["stage"] == "draft"
        assert calls == before + [missing[0]]
        assert not any(kind == "video" for kind, _ in api.execute_calls)


def test_unknown_billing_and_partial_refunds_block_image_retries(monkeypatch):
    from types import SimpleNamespace

    item = SimpleNamespace(
        input_snapshot={"label":"寻人资料册"}, target_entity_type="resource_asset",
        attempt_count=1, target_entity_id="p7",
    )
    monkeypatch.setattr(asset_retry, "_is_uncharged_image", lambda *args: True)
    job = SimpleNamespace(
        result_staged=False, user_id="a", status="provider_result_missing_no_charge",
        provider_reference_id="req", provider_reference_type="request", model="model",
        quote_pricing_version="v", quote_quota_per_unit=10, quote_estimated_quota=900,
    )
    hold = SimpleNamespace(user_id="a", status="released", captured_at=None, released_at=True)
    receipt = SimpleNamespace(
        reference_id="req", reference_type="request", model="model",
        pricing_version="v", quota_per_unit=10, settled_at=True, cost_amount_micro=0,
        status="refunded", quota=450, refunded_quota=450,
    )
    assert not asset_retry._failure(item, job, hold, None, None).manual
    assert not asset_retry._failure(item, job, hold, receipt, None).manual
    receipt.quota, receipt.refunded_quota = 0, 900
    assert asset_retry._failure(item, job, hold, receipt, None).automatic
    assert not asset_retry._failure(item, job, hold, receipt, "debit").manual
    hold.status = "captured"
    assert not asset_retry._failure(item, job, hold, receipt, None).manual
