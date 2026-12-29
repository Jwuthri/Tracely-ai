"""Preview and atomically apply today's rates to selected unpriced application calls."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracely.auth import Principal
from tracely.domain.cost import cost_details
from tracely.infrastructure import spans
from tracely.infrastructure.db.models import CostRecovery, Project, User
from tracely.infrastructure.llm import provider
from tracely.infrastructure.spans import cost_recovery as store
from tracely.infrastructure.spans import rollup

# Bound transaction duration and the number of per-trace advisory locks taken.
BATCH = 250


class InvalidRecovery(Exception):
    pass


class StalePreview(Exception):
    pass


def _rates(model, custom):
    price = provider.resolve_rate(model)
    if price and any(price):
        return "catalog", price, provider.resolve_cache_rate(model) or (None, None)
    fallback = custom.get(model)
    if fallback:
        return "workspace", (fallback["input"], fallback["output"]), (None, None)
    return None


def _estimate(row, source, price, cache_rate):
    usage = row["usage_details"]
    if not usage or any(type(n) is not int or n < 0 for n in usage.values()):
        return {}
    # A partial catalog match must not silently give the other direction away.
    if (usage.get("input") or usage.get("total")) and price[0] is None:
        return {}
    if usage.get("output") and price[1] is None:
        return {}
    try:
        cache = {"read": int(row["cached"] or 0), "write": int(row["written"] or 0)}
    except (TypeError, ValueError):
        return {}
    if min(cache.values()) < 0 or sum(cache.values()) > usage.get("input", 0):
        return {}
    details = cost_details(price, usage, cache if source == "catalog" else None, cache_rate)
    return details if all(0 <= n < 1_000_000 for n in details.values()) and sum(details.values()) > 0 else {}


def plan(rows: list, rates: dict) -> tuple[dict, list]:
    """Amounts and rates are always computed server-side, never supplied by the reviewer."""
    if len(rows) > store.MAX_SCAN:
        raise InvalidRecovery("More than 5,000 unpriced candidates. Select a shorter range.")
    updates, monthly = [], []
    by_model, prices = {}, {}
    eligible = 0
    for row in rows:
        model = row["model_id"]
        if model not in prices:
            prices[model] = _rates(model, rates)
        quote = prices[model]
        if not quote:
            continue
        details = _estimate(row, *quote)
        if not details:
            continue
        eligible += 1
        if len(updates) == BATCH:
            continue
        source, (ip, op), (read, write) = quote
        amount = math.fsum(details.values())
        info = by_model.setdefault(model, {
            "model": model, "source": source, "input": ip, "output": op,
            "cache_read": read, "cache_write": write, "calls": 0, "usd": 0,
        })
        info["calls"] += 1
        info["usd"] += amount
        if row["monthly"]:
            monthly.append(amount)
        updates.append({"trace_id": row["trace_id"], "span_id": row["span_id"],
                        "details": details, "amount": amount})
    return {
        "calls": len(updates), "eligible": eligible, "models": list(by_model.values()),
        "usd": math.fsum(u["amount"] for u in updates), "month_usd": math.fsum(monthly),
    }, updates


def history(session: Session, project: str) -> list[dict]:
    records = session.execute(
        select(CostRecovery, User.email).outerjoin(User, User.id == CostRecovery.actor_id)
        .where(CostRecovery.project_id == project)
        .order_by(CostRecovery.created_at.desc(), CostRecovery.id).limit(20)
    )
    return [{**r.details, "id": r.id, "at": r.created_at, "actor": email} for r, email in records]


def review(session: Session, caller: Principal, start: datetime, end: datetime,
           confirmation: str | None) -> dict:
    project = caller.project_id
    if confirmation and not spans.POSTGRES:
        raise InvalidRecovery("Recovery is preview-only on ClickHouse.")
    owner = session.get(Project, project, with_for_update=bool(confirmation))
    if not owner:
        raise StalePreview
    window = {"start": start.isoformat(), "end": end.isoformat()}
    if confirmation:
        applied = session.get(CostRecovery, confirmation)
        if applied:
            if (applied.project_id != project or applied.actor_id != caller.user_id
                    or any(applied.details[k] != v for k, v in window.items())):
                raise StalePreview
            return {**applied.details, "applied": True, "replayed": True}

    month = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    conn = session.connection() if spans.POSTGRES else None
    rows = store.candidates(conn, project, start, end, month)
    totals, updates = plan(rows, owner.model_rates or {})
    report = {**window, **totals}
    fingerprint = json.dumps(
        [project, caller.user_id, month.isoformat(), report, rows, updates], sort_keys=True,
    )
    preview = hashlib.sha256(fingerprint.encode()).hexdigest()
    if not confirmation:
        return {**report, "applied": False, "preview": preview if updates and spans.POSTGRES else None}

    if not updates or confirmation != preview:
        raise StalePreview
    # Project lock serializes rate edits and recoveries. Ingestion uses sorted trace
    # locks. Recheck the underlying spans after taking those locks, before writing.
    rollup.lock(conn, project, (u["trace_id"] for u in updates))
    if store.candidates(conn, project, start, end, month) != rows:
        raise StalePreview
    if not store.apply(conn, project, updates):
        raise StalePreview
    session.add(CostRecovery(id=preview, project_id=project, actor_id=caller.user_id, details=report))
    session.commit()
    return {**report, "applied": True, "replayed": False}
