"""Health endpoint — a real readiness probe, not a static `ok`.

The read API can't serve a request without ClickHouse (traces/scores) and Postgres (registry), so
`/health` probes both and returns 503 when either is unreachable. The old static `{"status":"ok"}`
meant a backend with a dead DB pool reported healthy and kept taking traffic — the orchestrator
(docker/Railway healthcheck) could never route around it.
"""

from __future__ import annotations

import structlog
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from tracely.infrastructure import spans
from tracely.infrastructure.clickhouse.client import get_async_client
from tracely.infrastructure.db.engine import AsyncSessionLocal

router = APIRouter()
log = structlog.get_logger()


@router.get("/health/queue")
async def queue_health(strict: bool = False) -> JSONResponse:
    """The deployment's own vitals: queue depth, worker liveness, ingest freshness. 200 by
    default — a backlog must not make the orchestrator kill the API, it must make a human look.
    `degraded` + `problems` carry the verdict. `?strict=true` answers 503 when degraded, for an
    external uptime monitor that only reads the status code; never point a restart probe at it."""
    from tracely.domain.ops.selfcheck import evaluate
    from tracely.services.selfcheck_service import snapshot

    snap = await snapshot()
    verdict = evaluate(snap)
    return JSONResponse(
        status_code=503 if strict and verdict.degraded else 200,
        content={
            "degraded": verdict.degraded,
            "problems": verdict.problems,
            "queue_depth": snap.queue_depth,
            "unacked": snap.unacked,
            "last_task_age_s": snap.last_task_age_s,
            "last_trace_age_s": snap.last_trace_age_s,
            "last_accept_age_s": snap.last_accept_age_s,
            "ingestion_status": snap.ingestion_status,
            "beat_age_s": snap.beat_age_s,
        },
    )


@router.get("/health")
async def health() -> JSONResponse:
    deps: dict[str, str] = {}

    if not spans.POSTGRES:  # on the Postgres store, the Postgres probe below covers spans too
        try:
            client = await get_async_client()
            deps["clickhouse"] = "ok" if await client.ping() else "error"
        except Exception as exc:  # unreachable / auth / pool exhausted
            log.warning("health_clickhouse_failed", error=str(exc))
            deps["clickhouse"] = "error"

    try:
        async with AsyncSessionLocal() as s:
            await s.execute(text("SELECT 1"))
        deps["postgres"] = "ok"
    except Exception as exc:
        log.warning("health_postgres_failed", error=str(exc))
        deps["postgres"] = "error"

    healthy = all(v == "ok" for v in deps.values())
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ok" if healthy else "degraded", "dependencies": deps},
    )
