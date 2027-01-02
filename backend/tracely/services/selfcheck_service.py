"""Gather the numbers behind `domain/ops/selfcheck.py`, and say something when they're bad.

Three consumers:
  • the beat task — logs `selfcheck` every tick (so log-based alerting has a heartbeat to watch)
    and pushes to the operator's channels when the verdict is degraded, deduped so a long outage
    pages once an hour rather than every five minutes;
  • `watch`, the same check from inside the API process — the only one that still runs when the
    worker is stuck or dead;
  • `GET /health/queue` — the same snapshot on demand, for a dashboard or an uptime probe.
"""

from __future__ import annotations

import asyncio
import time

import structlog

from tracely.config import settings
from tracely.domain.ops.selfcheck import INGEST_STALE_S, Snapshot, Verdict, evaluate, summarize
from tracely.infrastructure.notifications.dispatch import dispatch_alert
from tracely.infrastructure.queue.celery_app import BACKGROUND_PRIORITY

log = structlog.get_logger()

# Redis keys the worker stamps as it goes — cheap heartbeats, no extra store.
LAST_TASK_KEY = "tracely:ops:last_task"
# The old last_accept key included internal checks and samples. Start fresh on upgrade.
LAST_ACCEPT_KEY = "tracely:ops:live_accept"
LAST_WRITE_KEY = "tracely:ops:live_write"
FIRST_PENDING_KEY = "tracely:ops:live_pending"
BEAT_KEY = "tracely:ops:last_beat"
# Not the old `last_alert`: that key was written without an expiry, and `SET NX` on it would mute
# every page for ever.
ALERT_KEY = "tracely:ops:alerted"
ALERT_EVERY_S = 60 * 60
WATCH_EVERY_S = 5 * 60
CONFIRM_AFTER_S = 60


def _redis():
    from tracely.infrastructure.redis_client import sync_redis

    return sync_redis()


# Only start the grace period if the worker hasn't already written since enqueue
# began. Keep the first pending time through a burst, expire it after a quiet hour.
# Doing the compare + set atomically also covers an extremely fast worker.
_ACCEPT = """
if tonumber(redis.call('get', KEYS[1]) or '0') >= tonumber(ARGV[1]) then return 0 end
redis.call('set', KEYS[1], ARGV[1])
if tonumber(redis.call('get', KEYS[2]) or '0') < tonumber(ARGV[1]) then
    redis.call('set', KEYS[3], ARGV[1], 'NX')
    redis.call('expire', KEYS[3], ARGV[2])
end
return 1
"""


def stamp(key: str, at: float | None = None) -> None:
    """These heartbeats must never interrupt ingestion or trigger a duplicate write."""
    try:
        client = _redis()
        now = str(time.time() if at is None else at)
        if key == LAST_ACCEPT_KEY:
            client.eval(_ACCEPT, 3, key, LAST_WRITE_KEY, FIRST_PENDING_KEY, now, INGEST_STALE_S)
        elif key == LAST_WRITE_KEY:
            with client.pipeline() as pipe:
                pipe.set(LAST_WRITE_KEY, now)
                pipe.delete(FIRST_PENDING_KEY)
                pipe.execute()
        else:
            client.set(key, now)
    except Exception as exc:  # noqa: BLE001
        log.debug("selfcheck_stamp_failed", key=key, error=str(exc))


async def snapshot() -> Snapshot:
    """Measure the deployment. Every field is best-effort; None means unmeasurable."""
    queue_depth = unacked = 0
    last_task = last_accept = last_trace_age = pending_age = beat = None
    measurable = False
    try:
        client = _redis()
        queue = settings.celery_queue or "ingestion"
        # Redis holds the low-priority messages (audit slices) in a list of their own.
        queue_depth = sum(
            int(client.llen(key) or 0) for key in (queue, f"{queue}\x06\x16{BACKGROUND_PRIORITY}")
        )
        # Prefetched tasks leave the list, so LLEN alone reads 0 while the worker is buried —
        # Celery parks those in the `unacked` hash (verified: a backlog is invisible without it).
        unacked = int(client.hlen("unacked") or 0)
        # Read both sides together. A missing key is normal on a quiet deployment,
        # whereas a failed Redis read cannot establish that traffic is quiet.
        raw = client.mget(
            [LAST_TASK_KEY, LAST_ACCEPT_KEY, LAST_WRITE_KEY, FIRST_PENDING_KEY, BEAT_KEY]
        )
        now = time.time()
        last_task, last_accept, last_trace_age, pending_age, beat = (
            max(0.0, now - float(value)) if value is not None else None for value in raw
        )
        measurable = True
    except Exception as exc:  # noqa: BLE001 — Redis down IS the finding, not a crash
        log.warning("selfcheck_redis_unreachable", error=str(exc))

    disk_free_pct = None
    try:
        from tracely.infrastructure.spans import async_reader

        disk_free_pct = await async_reader.store_health()
    except Exception as exc:  # noqa: BLE001
        measurable = False
        log.warning("selfcheck_span_store_unreachable", error=str(exc))

    return Snapshot(
        queue_depth=queue_depth,
        unacked=unacked,
        last_task_age_s=last_task,
        last_trace_age_s=last_trace_age,
        # "Accepted recently" is what makes a stale store damning rather than just quiet: no
        # traffic and no new traces is a weekend, traffic and no new traces is an outage.
        accepted_recently=last_accept is not None and last_accept < INGEST_STALE_S,
        last_accept_age_s=last_accept,
        pending_age_s=pending_age,
        ingestion_measurable=measurable,
        beat_age_s=beat,
        disk_free_pct=disk_free_pct,
    )


def _channels() -> list[dict]:
    """Operator alert channels, from config — the same channel shape monitors use."""
    url = settings.ops_alert_webhook
    if not url:
        return []
    return [{"type": "slack" if "hooks.slack.com" in url else "webhook", "url": url}]


_alerted_at = 0.0  # this process's own memory of the last page, for when Redis cannot say


def _claim_alert() -> bool:
    """Once per ALERT_EVERY_S while degraded, across the beat task and every API replica: one
    `SET NX`, so two checkers never both page. An outage that pages every tick trains people to
    mute the channel, which is worse than not alerting at all."""
    global _alerted_at
    try:
        claimed = bool(_redis().set(ALERT_KEY, str(time.time()), nx=True, ex=ALERT_EVERY_S))
    except Exception:  # noqa: BLE001 — Redis down is itself worth a page: dedupe per process
        claimed = time.time() - _alerted_at >= ALERT_EVERY_S
    if claimed:
        _alerted_at = time.time()
    return claimed


def _release_alert() -> None:
    """Nobody received the page, so the next check has to try again."""
    global _alerted_at
    _alerted_at = 0.0
    try:
        _redis().delete(ALERT_KEY)
    except Exception as exc:  # noqa: BLE001
        log.debug("selfcheck_release_failed", error=str(exc))


async def run() -> dict:
    """One beat tick: prove beat and the worker are alive, then check. Never raises."""
    stamp(BEAT_KEY)
    return await check()


async def watch() -> None:
    """The same check from the API process, for as long as it runs.

    The beat task is executed BY the worker, so the one outage that matters most, a stuck or dead
    worker, also silences the check that should report it (production sat stuck for eight days
    that way in 2026-11). The API is a different process and sees the same Redis.

    Waits first: after a full restart the worker needs a moment to finish something. A bad reading
    is confirmed a minute later before it pages, because Redis reads here time out in 200 ms."""
    while True:
        await asyncio.sleep(WATCH_EVERY_S)
        try:
            if (await check(alert=False))["degraded"]:
                await asyncio.sleep(CONFIRM_AFTER_S)
                await check()
        except Exception as exc:  # noqa: BLE001 — the watcher must outlive whatever it watches
            log.warning("selfcheck_watch_failed", error=str(exc))


async def check(*, alert: bool = True) -> dict:
    """Measure, log, and page if degraded."""
    snap = await snapshot()
    verdict: Verdict = evaluate(snap)
    payload = {
        "queue_depth": snap.queue_depth,
        "unacked": snap.unacked,
        "last_task_age_s": snap.last_task_age_s,
        "last_trace_age_s": snap.last_trace_age_s,
        "last_accept_age_s": snap.last_accept_age_s,
        "ingestion_status": snap.ingestion_status,
        "beat_age_s": snap.beat_age_s,
        "disk_free_pct": snap.disk_free_pct,
        "degraded": verdict.degraded,
        "problems": verdict.problems,
    }
    if not verdict.degraded:
        log.info("selfcheck", **payload)
        return payload
    log.warning("selfcheck_degraded", **payload)
    channels = _channels()
    if alert and channels and _claim_alert():
        try:
            # In a thread: the sender is blocking, and the API calls this on its event loop.
            sent = await asyncio.to_thread(
                dispatch_alert,
                channels,
                title="Tracely deployment is degraded",
                summary=summarize(verdict),
                webhook_payload=payload,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("selfcheck_alert_failed", error=str(exc))
            sent = {"ok": 0}
        if not sent["ok"]:
            _release_alert()
    return payload
