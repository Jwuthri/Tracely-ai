"""An accepted batch survives an outage: exporters resend it, the worker waits, `reingest` finds it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError
from celery.exceptions import Retry
from httpx import ASGITransport, AsyncClient

from tracely.api import auth, main
from tracely.infrastructure.db.session import get_session
from tracely.api.routers import otlp
from tracely.otel import OtlpDecodeError
from tracely.services import reingest
from tracely.workers import tasks

TASK = tasks.ingest_otlp_blob


def _fail(monkeypatch, exc: Exception, retries: int) -> MagicMock:
    monkeypatch.setattr(tasks.IngestionService, "process_blob", MagicMock(side_effect=exc))
    monkeypatch.setattr(tasks, "record_worker_error", lambda p: None)
    retry = MagicMock(return_value=Retry())
    monkeypatch.setattr(TASK, "retry", retry)
    TASK.push_request(retries=retries)
    try:
        with pytest.raises((Retry, type(exc))):
            TASK.run("p", "k", "")
    finally:
        TASK.pop_request()
    return retry


def test_an_outage_is_waited_out_for_days(monkeypatch):
    waits = [
        _fail(monkeypatch, OSError("down"), n).call_args.kwargs["countdown"]
        for n in range(TASK.max_retries)
    ]
    assert waits[:3] == [5, 10, 20] and max(waits) == 300
    assert sum(waits) > 2.9 * 86400


@pytest.mark.parametrize("exc", [
    OtlpDecodeError("bad"), ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject"),
])
def test_a_body_no_retry_can_save_is_not_retried(monkeypatch, exc):
    _fail(monkeypatch, exc, 0).assert_not_called()


async def test_a_batch_that_was_not_accepted_answers_503_so_exporters_resend_it(monkeypatch):
    monkeypatch.setattr(otlp, "ingest_otlp", MagicMock(side_effect=OSError("blob store down")))
    monkeypatch.setitem(main.app.dependency_overrides, auth.get_project_id, lambda: "p")
    monkeypatch.setitem(main.app.dependency_overrides, get_session, lambda: None)
    transport = ASGITransport(app=main.app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        r = await client.post("/v1/traces", content=b"")
    assert r.status_code == 503 and r.headers["retry-after"] and "blob" not in r.text


def test_reingest_queues_only_what_is_missing(monkeypatch):
    now = datetime.now(UTC)
    bodies = {
        "stored.pb": [{"trace_id": "a", "span_id": "1"}],
        "lost.pb": [{"trace_id": "b", "span_id": "1"}],
        "half.json": [{"trace_id": "a", "span_id": "1"}, {"trace_id": "a", "span_id": "2"}],
        "eval.json": [{"trace_id": "c", "span_id": "1", "internal_kind": "eval"}],
        "expired.pb": [{"trace_id": "d", "span_id": "1", "start_time": now - timedelta(days=8)}],
    }
    for events in bodies.values():
        for e in events:
            e.setdefault("start_time", now - timedelta(days=6))
    monkeypatch.setattr(reingest, "plan_windows", lambda: {"p": 7})
    monkeypatch.setattr(reingest.s3, "project_ids_in_storage", lambda: {"p", "deleted"})
    monkeypatch.setattr(reingest.s3, "otlp_blob_keys", lambda pid, since: list(bodies))
    monkeypatch.setattr(reingest.s3, "get_blob", lambda key: key)
    monkeypatch.setattr(reingest, "decode_request", lambda raw, ct: raw)
    monkeypatch.setattr(reingest, "events_from_request", lambda raw, pid: bodies[raw])
    monkeypatch.setattr(reingest, "SyncSessionLocal", MagicMock())
    monkeypatch.setattr(reingest.repositories, "project_get", lambda s, pid: pid == "p")
    reader = MagicMock()
    reader.read_spans = lambda pid, tid: [{"span_id": "1"}] if tid == "a" else []
    monkeypatch.setattr(reingest.spans, "TraceReader", lambda: reader)
    delay = MagicMock()
    monkeypatch.setattr(TASK, "delay", delay)
    since = datetime(2026, 11, 8, tzinfo=UTC)

    assert reingest.reingest(since) == {"p": 2}
    delay.assert_not_called()
    assert reingest.reingest(since, apply=True) == {"p": 2}
    assert [c.args for c in delay.call_args_list] == [
        ("p", "lost.pb", "application/x-protobuf"), ("p", "half.json", "application/json"),
    ]
