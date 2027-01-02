"""Put saved traces back: find raw OTLP bodies whose spans never reached the span store and queue them.

    python -m tracely.services.reingest --since 2026-11-08            # count them
    python -m tracely.services.reingest --since 2026-11-08 --apply    # queue them

Every body is stored before it is queued, so losing the queue (a flushed Redis) or running out of
ingest retries loses no data, only the work. Bodies already stored are skipped, so nothing is graded,
and paid for, twice; so are traces past their workspace's retention, which are absent on purpose.

It cannot tell a trace that was lost from one somebody deleted: deleting a conversation keeps its raw
body. That is why it only counts until `--apply`. Keep `--since` close to the outage.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta

import structlog

from tracely.config import settings
from tracely.infrastructure import spans
from tracely.infrastructure.blob import s3
from tracely.infrastructure.db import repositories
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.otel import OtlpDecodeError, decode_request, events_from_request
from tracely.services.audit_traffic import file_audit_spans
from tracely.services.retention_service import plan_windows

log = structlog.get_logger()


def _content_type(key: str) -> str:
    return "application/x-protobuf" if key.endswith(".pb") else "application/json"


def _aware(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _is_missing(project_id: str, key: str, kept_since: datetime) -> bool:
    """Whether any customer span of this body should be in the store and is not."""
    try:
        events = events_from_request(decode_request(s3.get_blob(key), _content_type(key)), project_id)
    except OtlpDecodeError as exc:
        log.warning("reingest_undecodable", key=key, error=str(exc))
        return False
    file_audit_spans(project_id, events)
    # Recordings of Tracely's own work are replaced when re-recorded: an old body is not a loss.
    sent: dict[str, set[str]] = {}
    for e in events:
        if e.get("trace_id") and not e.get("internal_kind") and _aware(e["start_time"]) >= kept_since:
            sent.setdefault(e["trace_id"], set()).add(e["span_id"])
    reader = spans.TraceReader()
    return any(
        ids - {row["span_id"] for row in reader.read_spans(project_id, trace_id)}
        for trace_id, ids in sent.items()
    )


def reingest(since: datetime, project_id: str | None = None, *, apply: bool = False) -> dict[str, int]:
    """`{project: bodies missing}`, queued for ingestion when `apply`."""
    from tracely.workers.tasks import ingest_otlp_blob  # local: tasks imports the services

    windows = plan_windows()
    now = datetime.now(UTC)
    found: dict[str, int] = {}
    for pid in [project_id] if project_id else sorted(s3.project_ids_in_storage()):
        with SyncSessionLocal() as s:
            if not repositories.project_get(s, pid):
                continue  # a deleted workspace whose purge has not finished
        days = min(d for d in (windows.get(pid), settings.span_retention_days, 36_500) if d)
        for key in s3.otlp_blob_keys(pid, since):
            if _is_missing(pid, key, now - timedelta(days=days)):
                found[pid] = found.get(pid, 0) + 1
                if apply:
                    ingest_otlp_blob.delay(pid, key, _content_type(key))
    return found


def main() -> None:
    p = argparse.ArgumentParser(description="Re-ingest saved OTLP bodies whose spans are missing.")
    p.add_argument("--since", required=True, type=datetime.fromisoformat, help="UTC, e.g. 2026-11-08T14:00")
    p.add_argument("--project", help="one workspace id (default: all)")
    p.add_argument("--apply", action="store_true", help="queue them; without it, only count")
    a = p.parse_args()
    found = reingest(_aware(a.since), a.project, apply=a.apply)
    for pid, n in found.items():
        print(f"{pid}  {n} batches")
    total = sum(found.values())
    print(f"{total} missing batches " + ("queued" if a.apply else "found. Add --apply to queue them."))


if __name__ == "__main__":
    main()
