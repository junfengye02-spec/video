from datetime import timedelta
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import select

from server.app.billing.execution import (
    ProviderResultPending,
    execute_billed_provider_call,
)
from server.app.billing.models import BillingReconciliation, CostReceipt, GenerationJob
from server.app.billing.reconciliation import reconcile_due_jobs, reconcile_job_now
from server.app.provider.newapi import (
    AmbiguousNewApiResult,
    NewApiCallError,
    NewApiClient,
    PreparedNewApiRequest,
    ProviderTaskNotFound,
    ReceiptNotFound,
    UsageQuoteStatus,
    VideoTaskStatus,
)
from server.tests import test_billing_e2e as billing
from server.tests import test_newapi_client as api

e2e = billing.e2e
settings = api.settings
NOW = billing.NOW


def test_video_execution_extends_only_read_timeout_and_preserves_http_500(settings):
    transport = api.SequenceTransport(
        [
            httpx.Response(200, json=api.QUOTE),
            httpx.Response(500, content=b"private"),
        ]
    )
    client = NewApiClient(settings, transport=transport)
    request = PreparedNewApiRequest.json(
        "POST", "/v1/videos", {"model": "video-model", "seconds": 6}
    )
    scoped = client.quote("video", request)
    with pytest.raises(NewApiCallError):
        client.execute_quoted(
            "video", scoped.token_alias, request, scoped.quote.quote_id
        )
    quote, post = transport.requests
    assert quote.extensions["timeout"]["read"] == 30
    assert post.extensions["timeout"] == {
        "read": 180,
        "write": 30,
        "pool": 30,
        "connect": 30,
    }


def status(state, task=api.TASK_ID):
    stamp = int(NOW.timestamp())
    return UsageQuoteStatus(
        quote_id=billing.quote_id(1),
        status=state,
        reference_type="task" if task else None,
        reference_id=task,
        created_at=stamp,
        expires_at=stamp + 60,
        updated_at=stamp,
        consumed_at=stamp if task else None,
    )


def submit(e2e, error=NewApiCallError, quote_state="consuming"):
    client = e2e.newapi
    client.execute_quoted = Mock(side_effect=error("private"))
    client.get_quote_status = Mock(
        return_value=status(
            quote_state, None if quote_state == "quoted" else api.TASK_ID
        )
    )
    with pytest.raises(ProviderResultPending):
        execute_billed_provider_call(
            db=e2e.db,
            newapi=client,
            settings=e2e.settings,
            artifact_inspector=e2e.store.inspect_staged_artifact,
            user_id=billing.USER_ID,
            project_id=billing.PROJECT_ID,
            parent_job_id=None,
            capability="video",
            operation="shot:one",
            request=e2e.video_request(),
            now=NOW,
        )
    client.execute_quoted.assert_called_once()
    return e2e.db.scalars(select(GenerationJob)).one()


def machine(e2e):
    e2e.db.expire_all()
    return e2e.db.scalars(
        select(BillingReconciliation).where(BillingReconciliation.status == "open")
    ).one()


def poll(e2e, job):
    e2e.force_due(job.id)
    assert (
        reconcile_due_jobs(
            e2e.db,
            e2e.newapi,
            NOW + timedelta(days=2),
            1,
            settings=e2e.settings,
            media_store=e2e.store,
        )
        == 1
    )
    e2e.db.expire_all()
    e2e.newapi.execute_quoted.assert_called_once()


@pytest.mark.parametrize(
    "error, state",
    [
        (AmbiguousNewApiResult, "consuming"),
        (NewApiCallError, "consuming"),
        (AmbiguousNewApiResult, "quoted"),
    ],
)
def test_uncertain_post_is_not_replayed_and_releases_poll_lease(e2e, error, state):
    job = submit(e2e, error, state)
    row = machine(e2e)
    assert row.last_error == "video_submission_unconfirmed"
    assert (row.next_retry_at - row.updated_at).total_seconds() <= 6
    assert job.provider_reference_id == (api.TASK_ID if state == "consuming" else None)
    assert e2e.wallet().held_units > 0


@pytest.mark.parametrize(
    "quote, receipt",
    [
        ("consuming", None),
        ("consuming", "not_chargeable"),
        ("accepted", "settled"),
        ("failed", None),
        ("failed", "pending"),
        ("failed", "refund_pending"),
        ("failed", "settled"),
        ("failed", "mismatched"),
    ],
)
def test_missing_task_without_proof_stays_held_even_after_deadline(e2e, quote, receipt):
    job = submit(e2e)
    client = e2e.newapi
    client.get_video_task = Mock(side_effect=ProviderTaskNotFound("private"))
    client.get_quote_status.return_value = status(quote)
    client.get_task_receipt = (
        Mock(side_effect=ReceiptNotFound("private"))
        if not receipt
        else Mock(
            return_value=e2e.receipt(
                reference_type="task",
                reference_id=api.OTHER_TASK_ID
                if receipt == "mismatched"
                else api.TASK_ID,
                model=job.model,
                status="not_chargeable" if receipt == "mismatched" else receipt,
                cost_micro=1 if receipt == "settled" else 0,
            )
        )
    )
    poll(e2e, job)
    assert machine(e2e).last_error == "video_task_not_found"
    assert job.status == "receipt_pending"
    assert e2e.wallet().held_units > 0


@pytest.mark.parametrize("outcome", ["refunded", "not_chargeable"])
def test_failed_quote_and_matching_terminal_receipt_release_hold(e2e, outcome):
    job = submit(e2e)
    client = e2e.newapi
    client.get_video_task = Mock(side_effect=ProviderTaskNotFound("private"))
    client.get_quote_status.return_value = status("failed")
    client.set_receipt(
        e2e.receipt(
            reference_type="task",
            reference_id=api.TASK_ID,
            model=job.model,
            status=outcome,
            cost_micro=0,
            refunded_quota=1_449_000 if outcome == "refunded" else 0,
        )
    )
    poll(e2e, job)
    assert job.status == "failed_no_charge"
    assert e2e.wallet().held_units == 0
    assert e2e.count_entries(f"consume:{job.id}") == 0
    assert client.task_receipt_calls == [("video", "video-v1", api.TASK_ID)]


@pytest.mark.parametrize("refund", [0, 1_448_999, 1_449_000, 1_449_001])
def test_failed_video_with_zero_net_quota_requires_full_quoted_refund(e2e, refund):
    job = submit(e2e)
    e2e.newapi.get_video_task = Mock(
        return_value=VideoTaskStatus(id=api.TASK_ID, status="failed", progress=100)
    )
    e2e.newapi.set_receipt(
        e2e.receipt(
            reference_type="task",
            reference_id=api.TASK_ID,
            model=job.model,
            status="refunded",
            quota=0,
            cost_micro=0,
            refunded_quota=refund,
        )
    )
    poll(e2e, job)
    if refund == job.quote_estimated_quota:
        assert job.status == "failed_no_charge"
        assert e2e.wallet().held_units == 0
    else:
        assert job.status == "receipt_pending"
        assert e2e.wallet().held_units > 0
    assert e2e.count_entries(f"consume:{job.id}") == 0


@pytest.mark.parametrize("phase", ["unconfirmed", "visible", "staged"])
@pytest.mark.parametrize(
    "changes",
    [
        {"quota": 724_500, "refunded_quota": 724_500},
        {"quota": 1_449_000, "refunded_quota": 724_500},
        {"quota": 1, "refunded_quota": 1_449_000},
        {"status": "refund_pending"},
        {
            "status": "settled",
            "quota": 724_500,
            "refunded_quota": 724_500,
            "cost_amount_micro": 1_449_000,
        },
        {"reference_id": api.OTHER_TASK_ID},
        {"model": "wrong-model"},
        {"pricing_version": "sha256:wrong"},
        {"settled_at": None},
        {"cost_amount_micro": 1},
    ],
)
def test_video_waits_for_full_matching_refund(e2e, phase, changes):
    job = submit(e2e)
    if phase != "unconfirmed":
        # Once the task has been visible, subsequent polls have no wait marker.
        machine(e2e).last_error = None
        e2e.db.commit()
    if phase == "staged":
        e2e.stage_video(job, api.TASK_ID)
    client = e2e.newapi
    client.get_video_task = Mock(
        return_value=VideoTaskStatus(id=api.TASK_ID, status="failed")
    )
    full = e2e.receipt(
        reference_type="task",
        reference_id=api.TASK_ID,
        model=job.model,
        status="refunded",
        quota=0,
        refunded_quota=job.quote_estimated_quota,
        cost_micro=0,
    )
    client.get_task_receipt = Mock(side_effect=[full.model_copy(update=changes), full])
    held = e2e.wallet().held_units
    poll(e2e, job)
    assert job.status == "receipt_pending"
    assert machine(e2e).last_error == "video_submission_unconfirmed"
    assert e2e.wallet().held_units == held > 0
    assert (
        e2e.db.scalar(select(CostReceipt).where(CostReceipt.job_id == job.id)) is None
    )
    assert e2e.count_entries(f"consume:{job.id}") == 0

    poll(e2e, job)
    assert job.status == "failed_no_charge"
    assert e2e.wallet().held_units == 0
    assert e2e.count_entries(f"consume:{job.id}") == 0


def test_delayed_refund_requires_full_original_video_quota(e2e):
    job = submit(e2e)
    pending = e2e.receipt(
        reference_type="task",
        reference_id=api.TASK_ID,
        model=job.model,
        status="refund_pending",
        quota=job.quote_estimated_quota,
        cost_micro=0,
    )
    e2e.service.fail_job(job.id, pending)
    half = pending.quota // 2
    partial = pending.model_copy(
        update={"status": "refunded", "quota": half, "refunded_quota": half}
    )
    full = partial.model_copy(update={"quota": 0, "refunded_quota": pending.quota})
    for receipt, outcome in [(partial, "pending"), (full, "completed")]:
        e2e.newapi.set_receipt(receipt)
        assert (
            reconcile_job_now(
                e2e.db,
                e2e.newapi,
                job.id,
                NOW,
                settings=e2e.settings,
                media_store=e2e.store,
            )
            == outcome
        )
        assert e2e.count_entries(f"consume:{job.id}") == 0


def test_late_visibility_clears_unconfirmed_signal(e2e):
    job = submit(e2e)
    e2e.newapi.get_video_task = Mock(
        return_value=VideoTaskStatus(id=api.TASK_ID, status="in_progress", progress=40)
    )
    poll(e2e, job)
    assert machine(e2e).last_error is None
    assert e2e.wallet().held_units > 0


@pytest.mark.parametrize("prefix", ["", "video_recheck:"])
@pytest.mark.parametrize(
    "code", ["video_task_not_found", "video_submission_unconfirmed"]
)
def test_recheck_claim_is_in_flight_until_fenced_reschedule(e2e, prefix, code):
    from server.app.billing.lease import (
        claim_reconciliation,
        heartbeat_claim,
        reschedule_claim,
    )

    job = submit(e2e)
    machine(e2e).last_error = prefix + code
    e2e.db.commit()
    e2e.force_due(job.id)
    claim = claim_reconciliation(e2e.db, job_id=job.id, reason="provider_completion")
    assert claim.video_wait == code
    assert heartbeat_claim(e2e.db, claim)
    assert machine(e2e).last_error == "video_recheck:" + code
    assert (
        claim_reconciliation(e2e.db, job_id=job.id, reason="provider_completion")
        is None
    )
    assert reschedule_claim(e2e.db, claim, delay_seconds=5, last_error=claim.video_wait)
    assert machine(e2e).last_error == code


def test_task_poll_timeout_never_becomes_zero_charge(e2e, settings):
    job = submit(e2e)
    client = NewApiClient(
        settings, transport=api.SequenceTransport([httpx.ReadTimeout("private")])
    )
    e2e.newapi.get_video_task = lambda _, task: client.get_video_task("video-v1", task)
    poll(e2e, job)
    assert machine(e2e).last_error == "video_submission_unconfirmed"
    assert e2e.wallet().held_units > 0


@pytest.mark.parametrize("receipt", ["pending", "refund_pending", "settled"])
def test_confirmed_task_failure_still_needs_terminal_zero_cost(e2e, receipt):
    job = submit(e2e)
    e2e.newapi.get_video_task = Mock(
        return_value=VideoTaskStatus(id=api.TASK_ID, status="failed")
    )
    e2e.newapi.set_receipt(
        e2e.receipt(
            reference_type="task",
            reference_id=api.TASK_ID,
            model=job.model,
            status=receipt,
            cost_micro=2_898_000 if receipt == "settled" else 0,
        )
    )
    poll(e2e, job)
    assert machine(e2e).last_error == "video_submission_unconfirmed"
    assert e2e.wallet().held_units > 0


def test_missing_task_waits_for_accepted_quote_instead_of_polling_invalid_id(e2e):
    job = submit(e2e)
    client = e2e.newapi
    client.get_video_task = Mock(side_effect=ProviderTaskNotFound("private"))
    poll(e2e, job)
    for _ in range(4):
        row = machine(e2e)
        row.next_retry_at = None
        e2e.db.commit()
        poll(e2e, job)
    assert client.get_video_task.call_count == 1
    row = machine(e2e)
    assert (row.next_retry_at - row.updated_at).total_seconds() >= 295
    assert e2e.wallet().held_units > 0
    row.next_retry_at = None
    e2e.db.commit()
    client.get_quote_status.return_value = status("accepted")
    poll(e2e, job)
    assert client.get_video_task.call_count == 2
    assert client.execute_quoted.call_count == 1


def test_string_task_error_is_sanitized_without_changing_state(settings):
    transport = api.SequenceTransport([
        httpx.Response(200, json={"id": api.TASK_ID, "status": "failed", "error": "private"}),
        httpx.Response(200, json={"id": api.TASK_ID, "status": "in_progress", "error": ""}),
    ])
    client = NewApiClient(settings, transport=transport)
    value = client.get_video_task("video-v1", api.TASK_ID)
    assert value.status == "failed"
    assert value.error.code == "provider_error" and "private" not in repr(value)
    assert client.get_video_task("video-v1", api.TASK_ID).error is None
