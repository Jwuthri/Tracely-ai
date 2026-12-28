"""The deployment's own health verdict — the judgement only, no Redis or ClickHouse.

Each case is a real failure mode this deployment has had or would hide:
a buried worker, a dead worker behind a still-200 API, beat quietly stopping.
"""

from __future__ import annotations

from tracely.domain.ops.selfcheck import (
    INGEST_STALE_S,
    QUEUE_BACKLOG,
    WORKER_SILENT_S,
    Snapshot,
    evaluate,
    summarize,
)


def test_quiet_deployment_is_healthy():
    assert not evaluate(Snapshot()).degraded
    assert summarize(evaluate(Snapshot())) == "all clear"


def test_a_draining_burst_is_not_an_incident():
    """2k queued tasks with a worker chewing through them is a busy afternoon, not a page —
    but it is still worth saying out loud."""
    v = evaluate(Snapshot(queue_depth=QUEUE_BACKLOG + 1500, last_task_age_s=5))
    assert v.degraded
    assert "draining" in v.problems[0]
    assert "stuck" not in v.problems[0]


def test_deep_queue_plus_silent_worker_reads_as_stuck():
    v = evaluate(
        Snapshot(queue_depth=QUEUE_BACKLOG + 1, last_task_age_s=WORKER_SILENT_S + 60)
    )
    assert "looks stuck" in v.problems[0]


def test_prefetched_backlog_still_counts():
    """Celery moves prefetched tasks off the list into `unacked`, so LLEN reads ~0 while the
    worker is buried — the depth has to be the sum or the check misses the outage entirely."""
    v = evaluate(Snapshot(queue_depth=1, unacked=QUEUE_BACKLOG, last_task_age_s=WORKER_SILENT_S + 1))
    assert v.degraded


def test_a_little_work_and_a_silent_worker():
    v = evaluate(Snapshot(queue_depth=3, last_task_age_s=WORKER_SILENT_S + 1))
    assert "no task has finished" in v.problems[0]
    # …but silence with an empty queue is just an idle deployment
    assert not evaluate(Snapshot(queue_depth=0, last_task_age_s=WORKER_SILENT_S + 1)).degraded


def test_accepted_spans_that_never_landed():
    """The quiet one: ingest keeps 202-ing while nothing reaches ClickHouse."""
    v = evaluate(Snapshot(accepted_recently=True, last_trace_age_s=INGEST_STALE_S + 60))
    assert "last trace stored was" in v.problems[0]
    # unmeasurable is reported too — a check that silently skips is a check that isn't running
    assert evaluate(Snapshot(accepted_recently=True, last_trace_age_s=None)).problems == [
        "spans were accepted but the last trace stored was never"
    ]
    # no traffic + no new traces is a weekend, not an outage
    assert not evaluate(Snapshot(accepted_recently=False, last_trace_age_s=None)).degraded


def test_beat_death_is_visible():
    assert evaluate(Snapshot(beat_age_s=4 * 3600)).degraded
    assert not evaluate(Snapshot(beat_age_s=600)).degraded


def test_problems_are_summarized_for_one_line_alerts():
    v = evaluate(
        Snapshot(
            queue_depth=QUEUE_BACKLOG + 10,
            last_task_age_s=WORKER_SILENT_S + 10,
            accepted_recently=True,
            last_trace_age_s=INGEST_STALE_S + 10,
        )
    )
    assert len(v.problems) == 2
    assert "; " in summarize(v)


def test_a_filling_disk_is_an_incident_before_it_is_full():
    """The one resource whose exhaustion takes ClickHouse down with it — and the one that fills
    from ClickHouse's own logs rather than from customer traffic."""
    from tracely.domain.ops.selfcheck import DISK_FREE_PCT

    assert not evaluate(Snapshot(disk_free_pct=DISK_FREE_PCT + 1)).degraded
    v = evaluate(Snapshot(disk_free_pct=4.0))
    assert v.degraded and "disk is 4% free" in summarize(v)
    # Unmeasurable (old ClickHouse, restricted user) must not read as an empty disk.
    assert not evaluate(Snapshot(disk_free_pct=None)).degraded


def test_pending_after_a_recent_write_still_becomes_stalled():
    assert Snapshot(last_trace_age_s=1).ingestion_status == "flowing"
    assert Snapshot(last_trace_age_s=10 * 3600).ingestion_status == "quiet"
    pending = Snapshot(accepted_recently=True, last_trace_age_s=12, pending_age_s=3)
    assert pending.ingestion_status == "pending" and not evaluate(pending).degraded
    stalled = Snapshot(
        accepted_recently=True, last_trace_age_s=WORKER_SILENT_S + 12, pending_age_s=WORKER_SILENT_S
    )
    assert stalled.ingestion_status == "stalled" and evaluate(stalled).degraded


async def test_queue_reports_unknown_if_measurement_fails(client, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from tracely.infrastructure.spans import async_reader
    from tracely.services import selfcheck_service as ops

    redis = Mock()
    redis.llen.return_value = redis.hlen.return_value = 0
    redis.mget.return_value = [None] * 5
    monkeypatch.setattr(ops, "_redis", lambda: redis)
    reader = AsyncMock(return_value=None)
    monkeypatch.setattr(async_reader, "store_health", reader)

    quiet = (await client.get("/health/queue")).json()
    assert quiet["ingestion_status"] == "quiet" and not quiet["degraded"]
    assert quiet["last_accept_age_s"] is quiet["last_trace_age_s"] is None
    for method in (redis.mget, reader):
        method.side_effect = OSError("private connection details")
        response = await client.get("/health/queue")
        assert response.status_code == 200 and "private" not in response.text
        assert response.json()["ingestion_status"] == "unknown"
        assert response.json()["degraded"]
        assert (await client.get("/health/queue?strict=true")).status_code == 503
        method.side_effect = None
    assert (await client.get("/health/queue?strict=true")).status_code == 200


class _FakeRedis:
    """`SET NX EX` + `DELETE`, or an outage."""

    def __init__(self):
        self.keys, self.down = {}, False

    def set(self, key, value, nx=False, ex=None):
        if self.down:
            raise OSError("redis down")
        assert ex, "the claim must expire"
        return None if nx and key in self.keys else self.keys.setdefault(key, value) and True

    def delete(self, key):
        self.keys.pop(key, None)


async def _watch_ticks(monkeypatch, snaps, *, sent=1):
    """Run `watch` over `snaps`, one per check, then stop it. Returns the pages sent."""
    import asyncio

    import pytest

    from tracely.services import selfcheck_service as ops

    pages, sleeps, todo = [], [], list(snaps)

    async def sleep(s):
        sleeps.append(s)
        if not todo:
            raise asyncio.CancelledError

    async def snapshot():
        snap = todo.pop(0)
        if isinstance(snap, Exception):
            raise snap
        return snap

    def dispatch(channels, **kw):
        pages.append(kw["summary"])
        return {"ok": sent}

    monkeypatch.setattr(ops, "_alerted_at", 0.0)
    monkeypatch.setattr(ops.asyncio, "sleep", sleep)
    monkeypatch.setattr(ops, "snapshot", snapshot)
    monkeypatch.setattr(ops, "dispatch_alert", dispatch)
    monkeypatch.setattr(ops.settings, "ops_alert_webhook", "https://hooks.slack.com/x")
    with pytest.raises(asyncio.CancelledError):
        await ops.watch()
    assert sleeps[0] == ops.WATCH_EVERY_S  # the worker gets a moment after a restart
    return pages


_STUCK = Snapshot(queue_depth=41_712, last_task_age_s=8 * 86400)


async def test_the_api_pages_for_a_stuck_worker(monkeypatch):
    """The beat check runs ON the worker, so a stuck worker silenced it: eight days in prod."""
    from tracely.services import selfcheck_service as ops

    redis = _FakeRedis()
    monkeypatch.setattr(ops, "_redis", lambda: redis)
    # A failed check does not end the watcher; one bad reading that clears is not a page.
    pages = await _watch_ticks(monkeypatch, [OSError("boom"), _STUCK, Snapshot()])
    assert pages == []
    pages = await _watch_ticks(monkeypatch, [_STUCK] * 6)
    assert len(pages) == 1 and "looks stuck" in pages[0]  # once an hour, not once a check


async def test_a_page_nobody_received_is_retried(monkeypatch):
    from tracely.services import selfcheck_service as ops

    redis = _FakeRedis()
    monkeypatch.setattr(ops, "_redis", lambda: redis)
    assert len(await _watch_ticks(monkeypatch, [_STUCK] * 4, sent=0)) == 2


async def test_redis_being_down_still_pages_once(monkeypatch):
    from tracely.services import selfcheck_service as ops

    redis = _FakeRedis()
    redis.down = True
    monkeypatch.setattr(ops, "_redis", lambda: redis)
    down = Snapshot(ingestion_measurable=False)
    assert len(await _watch_ticks(monkeypatch, [down] * 6)) == 1


async def test_live_receipts_with_redis(monkeypatch):
    """Optional real Redis check. Use private keys to exercise the atomic writer race."""
    import os
    from unittest.mock import AsyncMock
    from uuid import uuid4

    import pytest
    import redis

    from tracely.infrastructure.spans import async_reader
    from tracely.services import selfcheck_service as ops

    if not (url := os.environ.get("TRACELY_TEST_REDIS_URL")):
        pytest.skip("TRACELY_TEST_REDIS_URL not set")
    client = redis.Redis.from_url(url)
    monkeypatch.setattr(ops, "_redis", lambda: client)
    monkeypatch.setattr(async_reader, "store_health", AsyncMock(return_value=None))
    keys = [uuid4().hex for _ in range(3)]
    for name, key in zip(("LAST_ACCEPT_KEY", "LAST_WRITE_KEY", "FIRST_PENDING_KEY"), keys):
        monkeypatch.setattr(ops, name, key)
    accept, write, first = keys
    now = ops.time.time()
    try:
        # The worker may finish before delay() returns. A late API stamp must not reopen it.
        ops.stamp(write, now - 1100)
        ops.stamp(accept, now - 1101)
        assert not client.exists(first)
        assert (await ops.snapshot()).ingestion_status == "flowing"
        # A later batch stuck after that write starts its own timer. More traffic
        # cannot postpone the warning indefinitely.
        ops.stamp(accept, now - 1000)
        ops.stamp(accept, now - 5)
        assert (await ops.snapshot()).ingestion_status == "stalled"
        assert 0 < client.ttl(first) <= INGEST_STALE_S
        client.expire(first, 0)  # simulate the pending timer expiring during a quiet hour
        ops.stamp(accept, now - 1)
        assert (await ops.snapshot()).ingestion_status == "pending"
        ops.stamp(write)
        assert (await ops.snapshot()).ingestion_status == "flowing"
    finally:
        client.delete(*keys)
        client.close()
