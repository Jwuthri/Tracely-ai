"""Tracely API entrypoint — `uvicorn tracely.api.main:app`."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from tracely.api.routers import (
    dashboards,
    model_providers,
    desktop,
    admin,
    analytics,
    audits,
    autopilot,
    inbox,
    readiness,
    twins,
    adaptive,
    audit_investigations,
    production_scenarios,
    workflow_coverage,
    incident_investigator,
    guardian,
    tool_contracts,
    judge_monitor,
    causes,
    agent_twins,
    scenario_library,
    study_history,
    petri_studies,
    memory_lab,
    memory_tests,
    minimize,
    agent_team,
    mutations,
    shadow,
    safety_rules,
    release_comparison,
    near_misses,
    assurance,
    intelligent_adaptive,
    policy_studio,
    audit_frameworks,
    audit_live,
    audit_safety,
    remediation_lab,
    campaigns,
    consensus,
    audit_reviews,
    remediation,
    audit_findings,
    audit_inbox,
    audit_schedules,
    intelligence,
    assistant,
    billing,
    cases,
    calibration,
    clusters,
    fixes,
    evaluations,
    experiments,
    evaluators,
    gate,
    health,
    ingestion,
    investigations,
    meta_analysis,
    models,
    monitors,
    otlp,
    prompts,
    releases,
    search,
    sessions,
    share,
    traces,
    scenarios,
)

from tracely.api import agent_actions, mcp_server
from tracely.api.routers import auth as auth_router
from tracely.api.routers import ingest_keys as ingest_keys_router
from tracely.api.routers import user_actions as user_actions_router
from tracely.api.user_actions import UserActionMiddleware
from tracely.auth import AuthError, provisioning
from tracely.config import settings
from tracely.infrastructure import spans
from tracely.infrastructure.db.engine import AsyncSessionLocal, async_engine, sync_engine
from tracely.log_config import configure_logging
from tracely.services import selfcheck_service

log = structlog.get_logger()


def _warm_pricing() -> None:
    """Lazy import: `provider` pulls the LLM stack, which must stay off the import path of a
    deployment that has no model configured (see the `llm_enabled()` rule)."""
    from tracely.infrastructure.llm.provider import warm_pricing_catalog

    warm_pricing_catalog()


def _init_sentry() -> None:
    """Optional Sentry init — no-op when `SENTRY_DSN` is unset or `sentry-sdk` isn't installed
    (we don't pin sentry-sdk as a hard dependency; operators add it in prod via `uv add sentry-sdk`)."""
    if not settings.sentry_dsn:
        return
    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
    except ImportError:
        log.warning("sentry_skipped_no_sdk", hint="pip install sentry-sdk")
        return
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.sentry_environment or settings.tracely_env,
        integrations=[FastApiIntegration()],
        # Default conservative — operators tune via the Sentry project UI / their own wrapper.
        traces_sample_rate=0.0,
    )


async def _retire_published_key() -> None:
    """A database that ever ran in dev mode holds the key printed in the docs. Auth refuses it once
    login is on; this deletes it, on the first boot after."""
    async with AsyncSessionLocal() as session:
        await provisioning.retire_published_key(session)
        await session.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    _init_sentry()
    log.info("api_startup", env=settings.tracely_env, auth_mode=settings.auth_mode)
    await _retire_published_key()
    # Model prices come from OpenRouter's published catalog, not a list we maintain. Loaded in the
    # background — a 10s network timeout must never hold up the health check.
    asyncio.create_task(asyncio.to_thread(_warm_pricing))
    # Watches the worker from outside it: a stuck worker cannot report itself.
    watcher = asyncio.create_task(selfcheck_service.watch())
    # The MCP endpoint's streamable-HTTP transport needs its session manager running for the
    # lifetime of the app; it has no lifespan of its own, so this is the only place to run it.
    async with mcp_server.mcp.session_manager.run():
        yield
    watcher.cancel()
    # Release pooled connections so reloads/restarts/shutdowns don't leak sockets + file descriptors.
    if not spans.POSTGRES:
        from tracely.infrastructure.clickhouse.client import close_async_client

        await close_async_client()
    await async_engine.dispose()
    sync_engine.dispose()


app = FastAPI(title="Tracely API", version="0.1.0", lifespan=lifespan)

app.add_middleware(UserActionMiddleware)

# The web app fetches the API via same-origin Next proxy routes. Allow direct browser calls from a
# local dev frontend on any port (dev/staging only — never punch a localhost hole in prod), plus the
# hosted frontend origin when configured (CORS for SaaS).
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin] if settings.frontend_origin else [],
    allow_origin_regex=None if settings.is_prod else r"http://localhost:\d+",
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AuthError)
async def _auth_error_handler(request: Request, exc: AuthError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": exc.detail})


@app.exception_handler(RequestValidationError)
async def _invalid_request_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI's own handler sends back the rejected input, which may be a key, token or password."""
    detail = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(Exception)
async def _unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Last-resort handler: log the unhandled error with request context (instead of a bare 500 with
    no trace) and return a generic body that never leaks internals to the client."""
    log.error(
        "unhandled_exception",
        path=request.url.path,
        method=request.method,
        error=str(exc),
        exc_info=exc,
    )
    if request.url.path == "/v1/traces":
        # Postgres, Redis or the blob store is down, so the batch was not accepted. OTLP exporters
        # resend on 503 and, by the spec, throw the batch away on 500.
        return JSONResponse(
            status_code=503, content={"detail": "temporarily unavailable"}, headers={"Retry-After": "5"}
        )
    return JSONResponse(status_code=500, content={"detail": "internal server error"})


app.include_router(health.router)
app.include_router(agent_actions.router)
app.include_router(ingestion.router)
app.include_router(ingest_keys_router.router)
app.include_router(user_actions_router.router)
app.include_router(otlp.router)
app.include_router(traces.router)
app.include_router(sessions.router)
app.include_router(search.router)
app.include_router(cases.router)
app.include_router(gate.router)
app.include_router(scenarios.router)
app.include_router(audits.router)
app.include_router(autopilot.router)
app.include_router(inbox.router)
app.include_router(desktop.router)
app.include_router(readiness.router)
app.include_router(twins.router)
app.include_router(adaptive.router)
app.include_router(audit_investigations.router)
app.include_router(production_scenarios.router)
app.include_router(workflow_coverage.router)
app.include_router(incident_investigator.router)
app.include_router(guardian.router)
app.include_router(tool_contracts.router)
app.include_router(judge_monitor.router)
app.include_router(causes.router)
app.include_router(agent_twins.router)
app.include_router(scenario_library.router)
app.include_router(study_history.router)
app.include_router(petri_studies.router)
app.include_router(memory_lab.router)
app.include_router(memory_tests.router)
app.include_router(minimize.router)
app.include_router(agent_team.router)
app.include_router(mutations.router)
app.include_router(shadow.router)
app.include_router(safety_rules.router)
app.include_router(release_comparison.router)
app.include_router(near_misses.router)
app.include_router(assurance.router)
app.include_router(intelligent_adaptive.router)
app.include_router(policy_studio.router)
app.include_router(audit_frameworks.router)
app.include_router(audit_live.router)
app.include_router(audit_safety.router)
app.include_router(remediation_lab.router)
app.include_router(campaigns.router)
app.include_router(consensus.router)
app.include_router(audit_reviews.router)
app.include_router(remediation.router)
app.include_router(audit_findings.router)
app.include_router(audit_inbox.router)
app.include_router(audit_schedules.router)
app.include_router(intelligence.router)
app.include_router(clusters.router)
app.include_router(fixes.router)
app.include_router(analytics.router)
app.include_router(dashboards.router)
app.include_router(releases.router)
app.include_router(investigations.router)
app.include_router(model_providers.router)
app.include_router(assistant.router)
app.include_router(evaluators.router)
app.include_router(evaluations.router)
app.include_router(experiments.router)
app.include_router(prompts.router)
app.include_router(meta_analysis.router)
app.include_router(calibration.router)
app.include_router(monitors.router)
app.include_router(share.router)
app.include_router(admin.router)
app.include_router(models.router)
# Always mounted, even for self-hosters: /api/billing/usage answers `billing_enabled: false`
# rather than 404ing the frontend's unconditional probe; the Stripe endpoints gate themselves.
app.include_router(billing.router)

# Auth: /auth/me + /auth/logout always; mode-specific endpoints gated by AUTH_MODE.
app.include_router(auth_router.common_router)
if settings.auth_mode == "local":
    app.include_router(auth_router.local_router)
elif settings.auth_mode == "clerk":
    app.include_router(auth_router.clerk_router)

# MCP (streamable HTTP) — the same API, driven by an agent. Authenticated per-request by the
# caller's own Bearer key, exactly like every router above. Wired at import so the session
# manager exists by the time `lifespan` runs it.
mcp_server.mount(app)
