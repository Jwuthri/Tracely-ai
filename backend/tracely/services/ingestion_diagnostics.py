"""Project-local observations. Only fixed error categories and timestamps go into Redis."""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from datetime import UTC, datetime, timedelta

from tracely.domain import otlp_payload as otlp
from tracely.infrastructure.redis_client import async_redis, sync_redis
from tracely.infrastructure.spans import async_reader

_ERROR_TTL = 86400
_REJECTIONS = {400: "invalid_payload", 413: "too_large", 415: "encoding", 429: "quota"}
_ERRORS = (*_REJECTIONS.values(), "delivery", "worker")
_PROBE_TIMEOUT = 8


def _key(project_id: str, code: str) -> str:
    return f"tracely:ingestion:{project_id}:{code}"


async def record_rejection(project_id: str, status: int) -> None:
    """Only after auth. A bad credential cannot be attributed to a workspace."""
    try:
        code = _REJECTIONS.get(status, "delivery")
        await async_redis().set(_key(project_id, code), time.time(), ex=_ERROR_TTL)
    except Exception:
        pass  # Monitoring must never change the original response or the retry policy.


def record_worker_error(project_id: str) -> None:
    try:
        sync_redis().set(_key(project_id, "worker"), time.time(), ex=_ERROR_TTL)
    except Exception:
        pass


async def recent_errors(project_id: str) -> list[dict] | None:
    try:
        stamps = await async_redis().mget([_key(project_id, code) for code in _ERRORS])
        errors = [
            {"code": code, "at": datetime.fromtimestamp(float(stamp), UTC)}
            for code, stamp in zip(_ERRORS, stamps, strict=True)
            if stamp
        ]
        return sorted(errors, key=lambda e: e["at"], reverse=True)
    except Exception:
        return None  # Unknown, distinct from an empty list.


def _sdk(row: dict) -> str | None:
    # Resource attributes are untrusted. Never reflect arbitrary strings, tokens or URLs.
    name = row["telemetry_sdk_name"].lower()
    language = row["telemetry_sdk_language"].lower()
    version = row["telemetry_sdk_version"]
    parts = []
    if name in {"opentelemetry", "tracely"}:
        parts.append({"opentelemetry": "OpenTelemetry", "tracely": "Tracely"}[name])
    if language in {
        "cpp",
        "dotnet",
        "erlang",
        "go",
        "java",
        "nodejs",
        "php",
        "python",
        "ruby",
        "rust",
        "swift",
        "webjs",
        "javascript",
        "js",
        "elixir",
        "android",
        "ios",
    }:
        parts.append(language)
    if re.fullmatch(r"v?\d{1,4}(?:\.\d{1,4}){1,3}(?:[-.]?(?:alpha|beta|rc)\.?\d{0,4})?", version):
        parts.append(version)
    return " ".join(parts) or None


async def snapshot(project_id: str, agents: dict[str, str], minutes: int | None) -> dict:
    """Use server write time, even if the exporter clock is skewed or spans are backfilled."""
    try:
        rows = await async_reader.latest_ingestion(project_id, [*agents, ""])
    except Exception:
        rows = None
    now = datetime.now(UTC)
    activity = []
    latest = {row["agent_id"]: row for row in rows or []}
    if "" in latest:  # deployments with DEFAULT_AGENT_SLUG disabled
        agents = {**agents, "": "Unassigned"}
    for agent_id, slug in agents.items():
        row = latest.get(agent_id)
        at = row["created_at"].replace(tzinfo=UTC) if row else None
        activity.append(
            {
                "agent_id": agent_id,
                "slug": slug,
                "last_trace_id": row["trace_id"] if row else None,
                "last_received_at": at,
                "sdk": _sdk(row) if row else None,
                "inactive": bool(minutes and at and now - at >= timedelta(minutes=minutes)),
            }
        )
    activity.sort(key=lambda a: (not a["inactive"], a["slug"]))
    return {
        "project_id": project_id,
        "as_of": now,
        "warning_minutes": minutes,
        "agents": activity if rows is not None else None,
        "errors": await recent_errors(project_id),
    }


async def reserve_probe(project_id: str) -> str | None:
    try:
        reserved = await async_redis().set(_key(project_id, "probe"), "1", ex=30, nx=True)
    except Exception:
        return "unavailable"
    return None if reserved else "cooldown"


def probe_payload() -> tuple[str, str, dict]:
    """No agent, customer input, model calls, quota charges or evaluation side effects."""
    trace, span = uuid.uuid4().bytes, uuid.uuid4().bytes[:8]
    now = time.time_ns()
    event = otlp.span(
        trace_id=trace,
        span_id=span,
        name="Tracely ingestion check",
        start_ns=now,
        end_ns=now,
        attributes=[otlp.attr("tracely.internal.kind", "ingestion_check")],
    )
    return trace.hex(), span.hex(), otlp.request([event], "tracely.ingestion_check")


async def verify_probe(project_id: str, trace_id: str, span_id: str) -> str:
    """An OTLP acknowledgement alone doesn't prove the worker persisted the span."""
    try:
        async with asyncio.timeout(_PROBE_TIMEOUT):
            while True:
                rows = await async_reader.trace_spans(project_id, trace_id)
                if any(
                    row["span_id"] == span_id
                    and row["metadata"].get("tracely.internal.kind") == "ingestion_check"
                    for row in rows
                ):
                    return "verified"
                await asyncio.sleep(0.75)
    except TimeoutError:
        return "pending"
    except Exception:
        return "read_failed"
