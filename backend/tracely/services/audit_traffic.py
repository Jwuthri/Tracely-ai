"""Which spans belong to a live audit (`domain/audit/live`), so that ingestion files them as
Tracely's own work and not as production traffic.

An agent continues whatever trace id its caller sends, so the id alone proves nothing: anyone who
learnt one could hide real traffic behind it. A span is an audit's only when the database says that
this project's audit issued that very id, and the span started while that conversation ran or soon
after. Whatever cannot be shown to be an audit's is ordinary traffic.

The span's own start time is compared, not the clock, so re-ingesting an old body files it the same.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

import structlog

from tracely.domain.audit import live
from tracely.infrastructure.db.audit_queries import live_rollouts
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.otel.attributes import _ns_to_dt

log = structlog.get_logger()

_SKEW = timedelta(minutes=5)  # between the agent's clock and ours
_LATE = timedelta(hours=1)  # an agent may still be working on a request the audit stopped waiting for

Key = tuple[str, datetime]  # a span's trace id (hex) and start time


def _aware(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def audit_spans(project_id: str, spans: Iterable[tuple[str | None, datetime | None]]) -> set[Key]:
    """Those of `spans` that answer a request one of this project's live audits made. Without a span
    that carries the mark, nothing is read."""
    marked = {(t, start) for t, start in spans if t and start and live.is_live_trace(t)}
    if not marked:
        return set()
    starts = [_aware(start) for _, start in marked]
    with SyncSessionLocal() as s:
        rows = live_rollouts(s, project_id, since=min(starts) - _LATE, until=max(starts) + _SKEW).all()
    windows = {
        live.trace_id(rollout_id, turn).hex(): (_aware(began) - _SKEW, _aware(ended) + _LATE if ended else None)
        for rollout_id, requests, began, ended in rows for turn in range(requests or 0)
    }
    found = set()
    for trace, start in marked:
        begin, end = windows.get(trace, (None, None))
        if begin and begin <= _aware(start) and (end is None or _aware(start) <= end):
            found.add((trace, start))
    return found


def file_audit_spans(project_id: str, events: list[dict]) -> None:
    """Mark the events an audited agent exported. They belong to the audit's thread and root, both
    emitted by `domain/audit/emit`."""
    ours = audit_spans(project_id, (
        (e.get("trace_id"), e.get("start_time")) for e in events if not e.get("internal_kind")
    ))
    for e in events if ours else ():
        if not e.get("internal_kind") and (e.get("trace_id"), e.get("start_time")) in ours:
            e.update(internal_kind="audit", conversation_id="", is_app_root=False)


def in_request(project_id: str, req) -> set[Key]:
    """`audit_spans` of a decoded OTLP export, for the acceptance check at the edge. Never fails:
    unsure is ordinary traffic."""
    try:
        return audit_spans(project_id, (
            (span.trace_id.hex(), _ns_to_dt(span.start_time_unix_nano))
            for rs in req.resource_spans for ss in rs.scope_spans for span in ss.spans
            if span.trace_id.startswith(live.MARK)
        ))
    except Exception as exc:  # noqa: BLE001 — an outage here must not refuse a customer's traces
        log.warning("audit_traffic_unchecked", project_id=project_id, error=str(exc)[:300])
        return set()
