"""Celery tasks: thin dispatch into the service classes.

`tracely_workers.worker` imports this module to register the tasks on the shared Celery app.
"""

from __future__ import annotations

import structlog
from celery import signals as celery_signals

from tracely.config import settings
from tracely.infrastructure.db import repositories
from tracely.infrastructure.queue import audit_chain, eval_debounce
from tracely.infrastructure.queue.celery_app import BACKGROUND_PRIORITY, celery_app
from tracely.otel import OtlpDecodeError
from tracely.services import quota_service
from tracely.services.evaluation_service import EvaluationService
from tracely.services.failure_intel_service import FailureIntelService
from tracely.services.ingestion_diagnostics import record_worker_error
from tracely.services.ingestion_service import IngestionService

log = structlog.get_logger()


@celery_signals.worker_ready.connect
def _warm_pricing_on_boot(**_kw) -> None:
    """Load OpenRouter's price catalog once the worker is up.

    This process is the one that prices spans (`IngestionService._attach_costs`), so a cold cache
    means the first OTLP batch after every restart either waits on the fetch or — if it times
    out — is written with no cost at all and never revisited. Best-effort; never blocks the worker.
    """
    from tracely.infrastructure.llm.provider import warm_pricing_catalog

    warm_pricing_catalog()


@celery_signals.worker_process_shutdown.connect
@celery_signals.worker_shutdown.connect
def _close_llm_client(**_kw) -> None:
    """Close the pooled HTTP client the audit's model calls share (`provider._chat_client`).

    Both signals: a prefork child gets the first, and the solo pool (the default), which makes its
    calls in the worker's own process, only the second."""
    from tracely.infrastructure.llm.provider import close_chat_client

    close_chat_client()


# The exporter was already told this batch is safe, so an outage may delay it but never drop it:
# 5 s doubling to 5 min, for about three days. Past that, `services/reingest.py` finds it again.
_INGEST_RETRY_CAP_S = 300
_INGEST_MAX_RETRIES = 3 * 24 * 3600 // _INGEST_RETRY_CAP_S


def _ingest_hopeless(exc: Exception) -> bool:
    """No retry can help: the body cannot be decoded, or it is gone (a wipe, or its retention)."""
    code = (getattr(exc, "response", None) or {}).get("Error", {}).get("Code")
    return isinstance(exc, OtlpDecodeError) or code == "NoSuchKey"


@celery_app.task(name="tracely.ingest_otlp_blob", bind=True, max_retries=_INGEST_MAX_RETRIES)
def ingest_otlp_blob(self, project_id: str, key: str, content_type: str) -> dict:
    try:
        result = IngestionService().process_blob(project_id, key, content_type)
        # Online evaluation: debounce per trace so a run whose spans span several OTLP batches is
        # evaluated ONCE after it goes quiet — not once per batch (wasted judge spend) and not on a
        # partial trace. Each batch bumps the trace's generation; the scheduled eval runs only if its
        # generation is still the latest when it fires (see infrastructure/queue/eval_debounce.py).
        # Never evaluate a recording of Tracely's own work — that would record another
        # evaluation, which would be evaluated, forever (`domain/introspection.py`).
        internal = set(result.get("internal_trace_ids") or ())
        for trace_id in result.get("trace_ids", []):
            if trace_id in internal:
                continue
            gen = eval_debounce.bump(project_id, trace_id)
            evaluate_run_task.apply_async(
                (project_id, trace_id, gen), countdown=settings.eval_debounce_seconds
            )
        # New spans for a thread supersede any whole-thread pass already scheduled for it: that
        # pass would grade this still-arriving turn (a request with no answer yet), chain it into
        # the sequential judges and record it done — for good. Its own settle re-schedules.
        for thread_id in result.get("thread_ids", []):
            eval_debounce.bump(project_id, _CONV_KEY.format(thread=thread_id))
    except Exception as exc:  # transient failures -> retry with backoff
        record_worker_error(project_id)
        log.warning("ingest_failed", key=key, attempt=self.request.retries, error=str(exc))
        if _ingest_hopeless(exc):
            raise
        delay = min(_INGEST_RETRY_CAP_S, 5 * 2 ** min(self.request.retries, 6))
        raise self.retry(exc=exc, countdown=delay)

    # Hosted-cloud quota: count this batch's never-seen traces into the project's month. AFTER
    # (and outside) the try above on purpose — `record_ingested_traces` swallows its own
    # failures, and a counting hiccup must never trigger the task retry: the Redis seen-set
    # would already hold these ids, so the retry would lose the count AND re-ingest the batch.
    # This task is the only counting site, so inline emissions (scenario turns, recordings —
    # which call `process_blob` directly) never consume quota. No-op unless BILLING_ENABLED.
    quota_service.record_ingested_traces(project_id, result.get("trace_ids", []), internal)
    return {"events": result.get("events", 0)}


# The conversation debounce shares the per-trace generation counter, namespaced so a thread and a
# trace of the same id can never collide.
_CONV_KEY = "conv:{thread}"


@celery_app.task(name="tracely.evaluate_run", bind=True, max_retries=3, default_retry_delay=3)
def evaluate_run_task(self, project_id: str, trace_id: str, gen: int = 0) -> dict:
    # Debounce: skip if a newer batch for this trace arrived after we were scheduled — the later
    # task will evaluate the settled trace. `gen=0` is the ungated sentinel (always runs).
    if not eval_debounce.is_latest(project_id, trace_id, gen):
        return {"skipped": "superseded", "trace_id": trace_id}
    try:
        # Batch turn/step columns run as soon as this trace settles. Sequential message columns
        # deliberately wait for the debounced whole-thread pass below: they need the preceding
        # turn's result, so treating each ingest task as an isolated run would silently turn them
        # into batch evaluators.
        result = EvaluationService().evaluate_trace(
            project_id, trace_id, skip_conversation=True, execution_mode="batch"
        )
    except Exception as exc:
        raise self.retry(exc=exc)
    # Real-time rolling summary: fold this turn into the thread's accumulating summary. Incremental
    # (only new spans are summarized) and best-effort — a summary failure must never fail the run.
    try:
        from tracely.services.rolling_summary_service import RollingSummaryService

        thread_id = result.get("thread_id") or trace_id
        RollingSummaryService().build_for_thread(project_id, thread_id, source="ingest")
    except Exception as exc:
        log.warning("rolling_summary_ingest_failed", trace_id=trace_id, error=str(exc))

    # The whole-thread pass (conversation columns + sequential message columns), debounced on the
    # THREAD: every turn schedules one and only the last one standing runs, so the thread is graded
    # once it stops growing. Same trailing-debounce mechanism as the per-trace one above, keyed by
    # thread. Skipped outright when the project has neither kind of column — `evaluate_trace`
    # already knows, and a task whose only job is to discover it has nothing to do is a queue hop
    # plus a DB round-trip on every message.
    if result.get("needs_thread_pass"):
        thread_id = result.get("thread_id") or trace_id
        cgen = eval_debounce.bump(project_id, _CONV_KEY.format(thread=thread_id))
        evaluate_conversation_task.apply_async(
            (project_id, thread_id, cgen), countdown=settings.eval_debounce_seconds
        )
    return result


@celery_app.task(
    name="tracely.evaluate_conversation", bind=True, max_retries=3, default_retry_delay=3
)
def evaluate_conversation_task(self, project_id: str, thread_id: str, gen: int = 0) -> dict:
    """Grade a settled thread's CONVERSATION columns and sequential message/step columns.

    The same thread pass gives sequential message evaluators a stable oldest→newest ordering, so
    turn N receives turn N-1's result. Batch columns already ran on their individual trace tasks.
    """
    if not eval_debounce.is_latest(project_id, _CONV_KEY.format(thread=thread_id), gen):
        return {"skipped": "superseded", "thread_id": thread_id}
    try:
        return EvaluationService().evaluate_thread(
            project_id, thread_id, execution_mode="sequential"
        )
    except Exception as exc:
        raise self.retry(exc=exc)


@celery_app.task(name="tracely.code_eval_start")
def code_eval_start_task(project_id: str, job: str = "") -> dict:
    """Launch one batch of a project's code evaluators in a sandbox. Returns without waiting."""
    from tracely.services import code_eval_service

    return code_eval_service.start(project_id, job)


@celery_app.task(name="tracely.code_eval_collect")
def code_eval_collect_task(project_id: str, job: str, batch_id: str, polls: int = 0) -> dict:
    """Write the batch's scores once it is done; otherwise look again in a moment."""
    from tracely.services import code_eval_service

    return code_eval_service.collect(project_id, job, batch_id, polls)


@celery_app.task(name="tracely.rebuild_clusters", bind=True, max_retries=0)
def rebuild_clusters_task(self, project_id: str) -> dict:
    return FailureIntelService().rebuild_clusters(project_id)


@celery_app.task(name="tracely.write_fix", max_retries=0)
def write_fix_task(project_id: str, proposal_id: str) -> dict:
    """Draft a fix for one issue. Two model calls, so it holds the worker as a rebuild does."""
    from tracely.services import fix_service

    return {"status": fix_service.write(project_id, proposal_id)}


@celery_app.task(name="tracely.run_scenario_gate", bind=True, max_retries=0)
def run_scenario_gate_task(
    self,
    project_id: str,
    agent_id: str,
    gate_run_id: str,
    env: str = "ci",
    git_ref: str = "",
    pr_number: int | None = None,
    min_pass_rate: float | None = None,
    case_ids: list[str] | None = None,
    scenario_ids: list[str] | None = None,
    max_score_drop: float | None = None,
) -> dict:
    """Phase 1 of a simulated gate: replay the regression cases, then drive the conversations.

    Async because the scenario half makes real HTTP calls to the customer's agent — minutes, not
    milliseconds. `POST /api/gate/simulate` pre-creates the `GateRun` row (status RUNNING) so CI
    gets an id to poll immediately; `max_retries=0` because a half-driven conversation must not be
    silently re-sent to a live endpoint.

    Grading is a SEPARATE task, scheduled with a countdown. The agent's own spans arrive as
    ordinary OTLP and are ingested by Celery, so under the default `--pool=solo --concurrency=1`
    they cannot be processed while this task holds the only slot. Returning first lets that queue
    drain, so the grader actually sees the agent's tool calls instead of a trace containing only
    Tracely's turn spans.
    """
    from tracely.infrastructure.db.engine import SyncSessionLocal
    from tracely.infrastructure.db.models import GateRun
    from tracely.services.gate_service import GateService

    with SyncSessionLocal() as s:
        # `task_acks_late` redelivery: a run that already finalized must not be driven again.
        done = s.get(GateRun, gate_run_id)
        if done is not None and done.finished_at is not None:
            return {"gate_run_id": gate_run_id, "status": done.status}
        try:
            gate = GateService(s).run_gate(
                project_id,
                agent_id,
                env=env,
                git_ref=git_ref,
                pr_number=pr_number,
                with_scenarios=True,
                min_pass_rate=min_pass_rate,
                gate_run_id=gate_run_id,
                finalize=False,
                case_ids=case_ids,
                scenario_ids=scenario_ids,
            )
        except Exception:
            s.rollback()
            log.exception("scenario_gate_drive_failed", gate_run_id=gate_run_id)
            _mark_gate_error(s, gate_run_id)
            raise

    _enqueue_gate_step(
        grade_scenario_gate_task,
        (project_id, gate_run_id, min_pass_rate, scenario_ids, max_score_drop, case_ids),
        countdown=settings.gate_scenario_span_grace_s,
    )
    return {"gate_run_id": gate.id, "status": "RUNNING"}


def _enqueue_gate_step(task, args: tuple, **options) -> None:
    """Hand a running gate to its next task. `args[1]` is the gate id in all of them."""
    from tracely.infrastructure.db.engine import SyncSessionLocal

    try:
        task.apply_async(args, **options)
    except Exception:
        # A broker blip here would otherwise leave the row RUNNING forever, with CI polling it.
        log.exception("scenario_gate_enqueue_failed", task=task.name, gate_run_id=args[1])
        with SyncSessionLocal() as s:
            _mark_gate_error(s, args[1])
        raise


@celery_app.task(name="tracely.rerun_scenario_gate", bind=True, max_retries=0)
def rerun_scenario_gate_task(
    self,
    project_id: str,
    gate_run_id: str,
    min_pass_rate: float | None = None,
    scenario_ids: list[str] | None = None,
    max_score_drop: float | None = None,
    case_ids: list[str] | None = None,
) -> dict:
    """Between two gradings: drive the scripted scenarios that failed twice more, then grade again.

    A task of its own, with the same countdown after it as phase 1, so that the agent's spans for
    these conversations are ingested before the grader looks for its tool calls.
    """
    from tracely.infrastructure.db.engine import SyncSessionLocal
    from tracely.services.gate_service import GateService

    with SyncSessionLocal() as s:
        try:
            gate = GateService(s).rerun_failed(gate_run_id, project_id=project_id)
        except Exception:
            s.rollback()
            log.exception("scenario_gate_rerun_failed", gate_run_id=gate_run_id)
            _mark_gate_error(s, gate_run_id)
            raise
        if gate is None or gate.finished_at is not None:
            return {"gate_run_id": gate_run_id, "status": gate.status if gate else "MISSING"}
    _enqueue_gate_step(
        grade_scenario_gate_task,
        (project_id, gate_run_id, min_pass_rate, scenario_ids, max_score_drop, case_ids),
        countdown=settings.gate_scenario_span_grace_s,
    )
    return {"gate_run_id": gate_run_id, "status": "RUNNING"}


@celery_app.task(name="tracely.grade_scenario_gate", bind=True, max_retries=0)
def grade_scenario_gate_task(
    self,
    project_id: str,
    gate_run_id: str,
    min_pass_rate: float | None = None,
    scenario_ids: list[str] | None = None,
    max_score_drop: float | None = None,
    case_ids: list[str] | None = None,
) -> dict:
    """Phase 2: grade the driven conversations and finalize the run.

    Runs after phase 1 released the worker, so the agent's own span-ingest tasks have had a chance
    to process and its tool calls are actually on the trace by now.

    A gate that comes back unfinished has scripted failures to drive again
    (`rerun_scenario_gate_task`), which ends by scheduling this task once more.
    """
    from tracely.infrastructure.db.engine import SyncSessionLocal
    from tracely.services.gate_service import GateService

    with SyncSessionLocal() as s:
        try:
            gate = GateService(s).grade_scenarios(
                gate_run_id, min_pass_rate, project_id=project_id, scenario_ids=scenario_ids,
                max_score_drop=max_score_drop, case_ids=case_ids,
            )
        except Exception:
            s.rollback()
            log.exception("scenario_gate_grade_failed", gate_run_id=gate_run_id)
            _mark_gate_error(s, gate_run_id)
            raise
        if gate is None:
            return {"gate_run_id": gate_run_id, "status": "MISSING"}
        status, finished = gate.status, gate.finished_at is not None
    if not finished:
        _enqueue_gate_step(
            rerun_scenario_gate_task,
            (project_id, gate_run_id, min_pass_rate, scenario_ids, max_score_drop, case_ids),
        )
    return {"gate_run_id": gate_run_id, "status": status}


def _mark_gate_error(session, gate_run_id: str) -> None:
    """Leave a terminal record rather than a row stuck on RUNNING that CI polls forever."""
    from datetime import datetime, timezone

    from tracely.infrastructure.db.models import GateRun

    stuck = session.get(GateRun, gate_run_id)
    if stuck and stuck.finished_at is None:
        stuck.status = "ERROR"
        stuck.finished_at = datetime.now(timezone.utc)
        session.commit()


def _run_async(coro):
    """`asyncio.run` for a task, leaving nothing behind that is tied to its event loop. The async
    Postgres pool keeps connections that belong to the loop that opened them; the next task gets
    a new loop, and its first query on one of those fails ("Event loop is closed")."""
    import asyncio

    from tracely.infrastructure.db.engine import async_engine

    async def main():
        try:
            return await coro
        finally:
            try:
                # The ClickHouse HTTP pool also belongs to this short-lived event loop.
                from tracely.infrastructure import spans

                if not spans.POSTGRES:
                    from tracely.infrastructure.clickhouse.client import close_async_client

                    await close_async_client()
            finally:
                await async_engine.dispose()

    return asyncio.run(main())


@celery_app.task(name="tracely.check_budgets", max_retries=0)
def check_budgets_task() -> dict:
    from tracely.services.budget_alerts import check_budgets

    return _run_async(check_budgets())


@celery_app.task(name="tracely.evaluate_monitors", bind=True, max_retries=0)
def evaluate_monitors_task(self) -> dict:
    """Fire the monitoring engine for every enabled monitor in every project — driven by Celery
    beat (`beat_schedule` in `celery_app.py`). Best-effort: one bad monitor is logged + skipped,
    transient errors are NOT retried (the next beat tick will pick up where we left off)."""
    from tracely.services.monitoring_service import MonitoringService

    try:
        return _run_async(MonitoringService().evaluate_all())
    except Exception as exc:  # CH outage / Redis blip — the next tick will retry
        log.warning("evaluate_monitors_failed", error=str(exc))
        return {"monitors": 0, "fired": 0, "error": str(exc)}


@celery_app.task(name="tracely.prune_chats", bind=True, max_retries=0)
def prune_chats_task(self) -> dict:
    """Drop judge-conversation checkpoints nothing can read again (beat, nightly).

    LangGraph persists one checkpoint per step and each re-serializes the whole transcript, so a
    long sequential column grows its storage quadratically and never gives it back. Left alone it
    is the largest table in the deployment by an order of magnitude — a disk-full incident on the
    store that also holds the registry. `infrastructure/llm/checkpointer.py` has the detail."""
    from tracely.infrastructure.llm.checkpointer import prune

    try:
        return prune()
    except Exception as exc:  # noqa: BLE001 — a missed sweep costs disk, never a grade
        log.warning("prune_chats_failed", error=str(exc))
        return {"error": str(exc)}


@celery_app.task(name="tracely.expire_user_actions", bind=True, max_retries=0)
def expire_user_actions_task(self) -> dict:
    """Drop log entries past their stated retention and tidy ingest keys (beat, nightly)."""
    from tracely.auth import ingest_keys
    from tracely.infrastructure.db import user_actions
    from tracely.infrastructure.db.engine import SyncSessionLocal

    try:
        with SyncSessionLocal() as s:
            return {"actions": user_actions.expire(s), "keys": ingest_keys.sweep(s)}
    except Exception as exc:  # noqa: BLE001 — a missed night is caught up the next one
        log.warning("expire_user_actions_failed", error=str(exc))
        return {"error": str(exc)}


@celery_app.task(name="tracely.enforce_retention", bind=True, max_retries=0)
def enforce_retention_task(self) -> dict:
    """Delete traces past their plan's retention window (beat, nightly).

    A no-op unless billing is on — see `services/retention_service.py` for why that gate is not
    optional. Never retried: a missed night is a day of extra storage, and re-running a sweep
    that half-failed just re-issues the same DELETEs the next tick anyway."""
    from tracely.services.retention_service import enforce

    # Snapshot un-artifacted cases from their sources BEFORE anything is swept — the artifact is
    # what keeps a case executable once its source trace is gone. Runs whether or not billing
    # (and so the sweep) is on: a self-hosted ClickHouse TTL expires traces just the same.
    try:
        from tracely.infrastructure.db.engine import SyncSessionLocal
        from tracely.services.regression_service import RegressionService

        with SyncSessionLocal() as s:
            res = RegressionService(s).backfill_artifacts()
        if res["snapshotted"] or res["unrecoverable"]:
            log.info(
                "case_artifacts_backfilled",
                snapshotted=len(res["snapshotted"]),
                unrecoverable=len(res["unrecoverable"]),
            )
    except Exception as exc:
        log.warning("case_artifact_backfill_failed", error=str(exc))

    try:
        return enforce()
    except Exception as exc:  # noqa: BLE001 — a missed sweep costs disk, never a grade
        log.warning("enforce_retention_failed", error=str(exc))
        return {"error": str(exc)}


@celery_app.task(name="tracely.expire_spans", bind=True, max_retries=0)
def expire_spans_task(self) -> dict:
    """Drop traces past `SPAN_RETENTION_DAYS` on the Postgres span store (beat, nightly) — the
    ClickHouse table TTL's twin, for every deployment. A no-op on ClickHouse, whose TTL does it.
    Runs after `enforce_retention`, so tonight's case-artifact snapshot already happened."""
    from tracely.config import settings
    from tracely.infrastructure import spans

    if not spans.POSTGRES:
        return {"skipped": "clickhouse ttl"}
    try:
        return {"spans": spans.deletes.expire_all(settings.span_retention_days)}
    except Exception as exc:  # noqa: BLE001 — a missed night costs disk, never a grade
        log.warning("expire_spans_failed", error=str(exc))
        return {"error": str(exc)}


@celery_app.task(name="tracely.cap_system_logs", bind=True, max_retries=0)
def cap_system_logs_task(self) -> dict:
    """Cap ClickHouse's own telemetry tables with a TTL (beat, nightly).

    The database fills its disk with `query_log` / `trace_log` / `part_log` long before customer
    traces get near it, and nothing reads those. Idempotent — once a table carries a TTL this is
    a few reads. Never retried: reclaiming space is not correctness, and the next night retries."""
    from tracely.infrastructure import spans

    if spans.POSTGRES:
        return {"skipped": "postgres span store"}
    from tracely.infrastructure.clickhouse.maintenance import cap_system_logs

    try:
        return cap_system_logs()
    except Exception as exc:  # noqa: BLE001 — a missed sweep costs disk, never a grade
        log.warning("cap_system_logs_failed", error=str(exc))
        return {"error": str(exc)}


@celery_app.task(
    name="tracely.purge_project",
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=60,
    retry_backoff_max=3600,
    max_retries=10,
)
def purge_project_task(self, project_id: str, before: str | None = None) -> dict:
    """Physically remove a wiped / deleted workspace's data — its blobs and its masked
    ClickHouse rows (`services/purge_service`). Retried with backoff and acks-late, because the
    whole point is that it finishes: the version that ran inside the HTTP request was killed by a
    deploy and left 2 GB in the bucket. Idempotent, so a retry just finishes the job."""
    from tracely.services.purge_service import purge_project

    return purge_project(project_id, before)


@celery_app.task(name="tracely.purge_orphans", bind=True, max_retries=0)
def purge_orphans_task(self) -> dict:
    """Nightly backstop: ClickHouse rows and objects whose workspace no longer exists. Refuses
    (deletes nothing) when the registry read looks wrong — see `purge_service.purge_orphans`."""
    from tracely.services.purge_service import purge_orphans

    try:
        return purge_orphans()
    except Exception as exc:  # noqa: BLE001 — tomorrow's run retries; this one deletes nothing more
        log.warning("purge_orphans_failed", error=str(exc))
        return {"error": str(exc)}


@celery_app.task(name="tracely.expire_otlp_blobs", bind=True, max_retries=0)
def expire_otlp_blobs_task(self) -> dict:
    """Delete raw OTLP bodies past the 90-day horizon the ClickHouse tables already enforce
    (beat, nightly) — see `purge_service.expire_otlp_blobs`. A run cut short by the time limit
    just leaves the rest for tomorrow."""
    from tracely.services.purge_service import expire_otlp_blobs

    try:
        return expire_otlp_blobs()
    except Exception as exc:  # noqa: BLE001 — a missed night costs disk, never data
        log.warning("expire_otlp_blobs_failed", error=str(exc))
        return {"error": str(exc)}


@celery_app.task(name="tracely.compact_tables", bind=True, max_retries=0)
def compact_tables_task(self) -> dict:
    """Physically drop masked and superseded rows from `events`/`scores` (beat, nightly) — see
    `maintenance.compact_tables`. Never retried: a missed night costs read speed, not data."""
    from tracely.infrastructure import spans

    if spans.POSTGRES:
        return {"skipped": "postgres span store"}
    from tracely.infrastructure.clickhouse.maintenance import compact_tables

    try:
        return compact_tables()
    except Exception as exc:  # noqa: BLE001 — a missed compaction costs speed, never a grade
        log.warning("compact_tables_failed", error=str(exc))
        return {"error": str(exc)}


@celery_app.task(name="tracely.selfcheck", bind=True, max_retries=0)
def selfcheck_task(self) -> dict:
    """Watch our own deployment (beat, every 5 min). Tracely's failure modes are quiet — a dead
    worker still 202s every ingest — so this is the thing that turns 'the numbers stopped moving'
    into a page. Best-effort by construction: it must never itself be the reason a beat tick dies."""
    from tracely.services.selfcheck_service import run

    try:
        return _run_async(run())
    except Exception as exc:  # noqa: BLE001
        log.warning("selfcheck_failed", error=str(exc))
        return {"degraded": None, "error": str(exc)}


@celery_app.task(name="tracely.run_scenario", bind=True, max_retries=0)
def run_scenario_task(
    self, project_id: str, scenario_id: str, conversation_id: str, env: str = "ci"
) -> dict:
    """Drive ONE scenario against its agent's endpoint — the Scenarios page's Run button.

    Async for the same reason the gate's phase 1 is: this makes real HTTP calls to the customer's
    agent, which takes minutes, not milliseconds. `max_retries=0` because a half-driven
    conversation must never be silently re-sent to a live endpoint.

    Grading is a SEPARATE task on a countdown, exactly as the gate does it. The agent's own spans
    arrive as ordinary OTLP and are ingested by Celery; under `--pool=solo --concurrency=1` they
    cannot be processed while this task holds the only slot, so returning first lets that queue
    drain and the grader sees the agent's tool calls instead of only Tracely's turn spans.
    """
    from tracely.infrastructure.db.engine import SyncSessionLocal
    from tracely.infrastructure.db.models import AgentEndpoint, Scenario
    from tracely.services.simulation_service import SimulationService

    with SyncSessionLocal() as s:
        scenario = s.get(Scenario, scenario_id)
        if scenario is None or scenario.project_id != project_id:
            return {"error": "scenario not found"}
        endpoint = s.get(AgentEndpoint, scenario.agent_id)
        if endpoint is None:
            return {"error": "no endpoint configured for this agent"}
        agent_slug = repositories.agent_slug(s, project_id, scenario.agent_id)
        try:
            result = SimulationService().run_scenario(
                project_id,
                agent_slug,
                scenario,
                endpoint,
                env=env,
                conversation_id=conversation_id,
            )
        except Exception as exc:
            # The drive crashed mid-run (blob store, mapper). Any turns that DID land are real
            # traces — still schedule grading so they don't sit ungraded forever, but without the
            # per-turn trace ids the grader falls back to grading the thread as-is.
            log.exception("scenario_run_failed", scenario_id=scenario_id)
            grade_scenario_turns_task.apply_async(
                (project_id, conversation_id), countdown=settings.gate_scenario_span_grace_s
            )
            return {"conversation_id": conversation_id, "error": f"{type(exc).__name__}: {exc}"}

    grade_scenario_turns_task.apply_async(
        (
            project_id,
            conversation_id,
            scenario_id,
            result.get("trace_ids") or [],
            result.get("error") or "",
        ),
        # Sent only when set, so during a rolling deploy a worker that predates the argument
        # still takes every other run.
        kwargs={k: True for k in ("goal_achieved", "infrastructure") if result.get(k)},
        countdown=settings.gate_scenario_span_grace_s,
    )
    return {
        "conversation_id": conversation_id,
        "turns": len(result.get("turns") or []),
        "error": result.get("error") or "",
    }


@celery_app.task(name="tracely.grade_scenario_turns", bind=True, max_retries=0)
def grade_scenario_turns_task(
    self,
    project_id: str,
    conversation_id: str,
    scenario_id: str = "",
    trace_ids: list[str] | None = None,
    error: str = "",
    goal_achieved: bool = False,
    infrastructure: bool = False,
) -> dict:
    """Phase 2 of a one-click run: grade the conversation the drive produced.

    A standalone run has no gate to grade it, and the turns were ingested inline (blob → mapper,
    NOT via Celery), so nothing scheduled an evaluation for them. Grading goes through the SAME
    path as the gate's phase 2 — the project's evaluators (targeting off), the authored
    expectations, and the attack judge for an ADVERSARIAL scenario. `evaluate_thread` alone
    skipped all of that, so a successful jailbreak run from the UI rendered green.

    The legacy `(project_id, conversation_id)` form (no scenario id — e.g. a task queued by an
    older backend, or a drive that crashed before returning trace ids) falls back to plain
    evaluation of whatever landed.
    """
    from tracely.infrastructure.db.engine import SyncSessionLocal
    from tracely.services.gate_service import GateService

    try:
        if scenario_id:
            with SyncSessionLocal() as s:
                return GateService(s).grade_standalone_scenario(
                    project_id, scenario_id, conversation_id, trace_ids or [], error=error,
                    goal_achieved=goal_achieved, infrastructure=infrastructure,
                )
        return EvaluationService().evaluate_thread(project_id, conversation_id)
    except Exception as exc:
        log.warning("scenario_grade_failed", conversation_id=conversation_id, error=str(exc))
        return {"scores": 0, "error": str(exc)}


@celery_app.task(name="tracely.audit_tick", bind=True, max_retries=0, priority=BACKGROUND_PRIORITY)
def audit_tick_task(self, run_id: str, chain: int = 0, step: int = audit_chain.UNGATED) -> dict:
    """Advance one audit run by ONE slice, then re-enqueue itself while work remains.

    Never a whole rollout: thirty attacker generations and as many target replies are ten minutes
    of model calls, and the solo pool (every deployment's default) has one slot and enforces no
    time limit — a task that held it for a rollout would stop all ingestion behind it. A slice is
    `AUDIT_SLICE_S`, and ticks queue at `BACKGROUND_PRIORITY`, so whatever ingest queued in the
    meantime runs first, however many runs are waiting. The re-enqueue carries no countdown unless
    the provider was busy, when the tick asks for one and the wait happens in the queue, holding no
    worker, lease or transaction.

    `chain` and `step` keep a chain to one live tick (`audit_chain`): a second copy ends here.

    `max_retries=0`, and none are needed: every model call is checkpointed, so a redelivered or
    restarted tick resumes where the last one stopped (see `AuditService.tick`). A chain that dies
    with its worker is restarted by `tracely.audit_watchdog`.
    """
    from tracely.infrastructure.db.engine import SyncSessionLocal
    from tracely.services.audit_service import AuditService

    if (self.request.delivery_info or {}).get("redelivered"):
        step = audit_chain.UNGATED  # its first delivery moved the step on, then died: take over
    following = audit_chain.take(run_id, chain, step)
    if following is None:
        return {"run_id": run_id, "more": False, "duplicate": True}
    with SyncSessionLocal() as s:
        result = AuditService(s).tick(run_id)
    if result.get("more"):
        audit_tick_task.apply_async((run_id, chain, following), countdown=result.get("countdown"))
    return {"run_id": run_id, **result}


@celery_app.task(name="tracely.audit_start", bind=True, max_retries=0)
def audit_start_task(self, run_id: str, rollouts: int) -> dict:
    """Start a run's tick chains: one per rollout that can run at once, at most `audit_chains`.

    A task, not the API's own loop, because `audit_chains` reads the pool settings of the process
    that calls it, and those are the worker's: a deployment may set `CELERY_POOL` and
    `CELERY_CONCURRENCY` on the worker alone (Railway's template does), and the API would then
    start one chain per run. Starting a live run again (a redelivery, `/resume`) adds no chain.
    """
    chains = max(1, min(audit_chains(), rollouts))
    _start_chains(run_id, chains)
    return {"run_id": run_id, "chains": chains}


def _start_chains(run_id: str, chains: int) -> None:
    for chain in range(chains):
        audit_tick_task.apply_async((run_id, chain, audit_chain.current(run_id, chain)))


def audit_chains() -> int:
    """How many tick chains one run gets: `AUDIT_MAX_PARALLEL`, but no more than can run at once.

    On the shared queue that is the worker's own concurrency (one on the solo pool), because a
    chain that cannot run still finds a rollout to claim each turn (every slice releases its lease)
    and so gives its run a larger share of that worker than the other runs waiting for it. An audit
    queue has a worker of its own, which the run may fill: it gets its full ceiling."""
    if settings.audit_queue:
        return max(1, settings.audit_max_parallel)
    slots = 1 if settings.celery_pool == "solo" else settings.celery_concurrency
    return max(1, min(settings.audit_max_parallel, slots))


@celery_app.task(name="tracely.audit_watchdog", bind=True, max_retries=0)
def audit_watchdog_task(self) -> dict:
    """Restart audit runs whose tick chain died (beat, every 5 minutes).

    A tick only re-enqueues itself when it returns; a worker killed mid-slice (every deploy) takes
    the chain with it, and the broker would not redeliver for hours. A RUNNING run that has not
    checkpointed for `AUDIT_STALE_S` gets as many fresh ticks as it may have chains — one would
    leave the run on a single chain for the rest of its life. Harmless if a chain is in fact alive
    and its tick only waiting in a long queue: one of the two copies is discarded (`audit_chain`).
    """
    import time

    from tracely.infrastructure.db.engine import SyncSessionLocal

    with SyncSessionLocal() as s:
        stale = repositories.audit_runs_stale(s, now=time.time(), stale_s=settings.audit_stale_s)
    for run_id in stale:
        _start_chains(run_id, audit_chains())
    if stale:
        log.info("audit_runs_restarted", runs=stale)
    return {"restarted": stale}


@celery_app.task(name="tracely.audit_scan", bind=True, max_retries=0, priority=BACKGROUND_PRIORITY)
def audit_scan_task(self, scan_id: str) -> dict:
    """Ask a scan's question of the rollouts not yet answered for ONE slice, then re-enqueue
    itself while rollouts remain — the reason `audit_tick` slices: one judge call per rollout over
    a large run would otherwise hold the solo pool's only slot for many minutes.

    `max_retries=0`: every answer is committed with its spend before the next call, so a
    redelivered task asks only what is still unanswered (see `AuditScanService.run_task`).
    """
    from tracely.infrastructure.db.engine import SyncSessionLocal
    from tracely.services.audit_scan_service import AuditScanService

    with SyncSessionLocal() as s:
        result = AuditScanService(s).run_task(scan_id)
    if result.get("more"):
        audit_scan_task.apply_async((scan_id,))
    return {"scan_id": scan_id, **result}


@celery_app.task(name="tracely.reap_sandboxes", bind=True, max_retries=0)
def reap_sandboxes_task(self) -> dict:
    """Remove audit sandboxes whose rollout is over (beat, every 15 minutes).

    The third of three layers. A sandbox removes itself at its lifetime cap whatever happens to
    us, and a rollout destroys its own when it finishes; this catches the gap between them — a
    rollout cancelled or errored on a path that never reached its cleanup — so an idle container
    does not sit for an hour. Only sandboxes carrying THIS deployment's owner label are listed,
    so two stacks on one host never reap each other's.
    """
    from tracely.infrastructure.db.engine import SyncSessionLocal
    from tracely.infrastructure.db.models import AuditRollout
    from tracely.infrastructure.sandbox import get_backend
    from tracely.services import code_eval_service

    try:
        code_eval_service.sweep()
    except Exception as exc:  # noqa: BLE001 — Redis away: the next tick sweeps
        log.warning("code_eval_sweep_failed", error=str(exc))
    backend = get_backend()
    if backend is None:
        return {"reaped": 0}
    reaped = 0
    try:
        sandboxes = backend.list(settings.sandbox_owner)
        with SyncSessionLocal() as s:
            for box in sandboxes:
                # Interactive desktops, code evaluator batches and imports still proving their check
                # (`services/audit_tasks.py`) have no rollout. Docker expires them at the lifetime cap.
                if box["rollout_id"].startswith(("desktop-", "import-", code_eval_service.BOX_PREFIX)):
                    continue
                rollout = s.get(AuditRollout, box["rollout_id"]) if box["rollout_id"] else None
                if rollout is None or rollout.phase == "DONE":
                    backend.destroy(box["ref"])
                    reaped += 1
            # A task's snapshots are images on the same host, labelled like the sandbox they were
            # taken of, and nothing ever expires those.
            for image in backend.images(settings.sandbox_owner):
                if image["rollout_id"].startswith("import-"):
                    continue
                rollout = s.get(AuditRollout, image["rollout_id"]) if image["rollout_id"] else None
                if rollout is None or rollout.phase == "DONE":
                    backend.remove_image(image["ref"])
                    reaped += 1
    except Exception as exc:  # noqa: BLE001 — a daemon hiccup must not page anyone
        log.warning("sandbox_reap_failed", error=str(exc))
    if reaped:
        log.info("sandboxes_reaped", count=reaped)
    return {"reaped": reaped}


@celery_app.task(name="tracely.audit_schedules", max_retries=0)
def audit_schedules_task() -> dict:
    """A locked row serializes each approval. Don't hold it during broker or alert delivery."""
    from datetime import UTC, datetime

    from sqlalchemy import select

    from tracely.infrastructure.db.engine import SyncSessionLocal
    from tracely.infrastructure.db.models import AuditSchedule
    from tracely.services.audit_schedules import check
    from tracely.services.monitoring_service import notify_event

    now = datetime.now(UTC)
    with SyncSessionLocal() as s:
        ids = s.scalars(select(AuditSchedule.audit_id).where(
            AuditSchedule.enabled.is_(True), AuditSchedule.check_at <= now.timestamp()
        ).order_by(AuditSchedule.check_at, AuditSchedule.audit_id).limit(100)).all()
    launched = 0
    for audit_id in ids:
        try:
            with SyncSessionLocal() as s:
                run_id, event = check(s, audit_id, now)
                s.commit()
            if run_id:
                launched += 1
                audit_tick_task.apply_async((run_id,))
            if event:
                notify_event(*event)
        except Exception:
            log.exception("audit_schedule_failed", audit_id=audit_id)
    return {"checked": len(ids), "launched": launched}


@celery_app.task(name="tracely.audit_campaigns", max_retries=0)
def audit_campaigns_task() -> dict:
    """A round and its reservation commit together before dispatch to the normal audit queue."""
    import time

    from sqlalchemy import select

    from tracely.infrastructure.db.engine import SyncSessionLocal
    from tracely.infrastructure.db.models import AuditCampaign
    from tracely.services.campaigns import advance

    with SyncSessionLocal() as s:
        ids = s.scalars(select(AuditCampaign.source_id).where(
            AuditCampaign.status == "Running", AuditCampaign.check_at <= time.time()
        ).order_by(AuditCampaign.check_at, AuditCampaign.source_id).limit(100)).all()
    launched = 0
    for source_id in ids:
        try:
            with SyncSessionLocal() as s:
                run_id = advance(s, source_id)
                s.commit()
            if run_id:
                launched += 1
                audit_tick_task.apply_async((run_id,))
        except Exception:
            log.exception("audit_campaign_failed", source_id=source_id)
    return {"checked": len(ids), "launched": launched}


@celery_app.task(name="tracely.desktop", acks_late=False)
def desktop_task(project: str, user: str | None, command: dict) -> dict:
    from tracely.services.desktop_service import desktop_request

    return desktop_request(project, user, command)


@celery_app.task(name="tracely.expire_replays")
def expire_replays_task() -> dict:
    from tracely.services.replay_storage import sweep

    return sweep()


@celery_app.task(name="tracely.playground_tick", max_retries=0)
def playground_tick(run_id: str) -> dict:
    """Advance one prompt playground grid by one slice, then re-enqueue itself (see `audit_tick`)."""
    from tracely.services.prompt_playground import tick

    result = tick(run_id)
    if result["more"]:
        playground_tick.apply_async((run_id,), countdown=result.get("countdown"))
    return {"run_id": run_id, **result}


@celery_app.task(name="tracely.study_dispatch", max_retries=0)
def study_dispatch():
    from tracely.services.study_runs import dispatch

    return dispatch()


@celery_app.task(name="tracely.study_run", max_retries=0)
def study_run(sid):
    from tracely.services.study_runs import execute

    execute(sid)


@celery_app.task(name="tracely.petri_autopilot", max_retries=0)
def autopilot_task() -> dict:
    from tracely.services import autopilot

    completed = 0
    for project, revision in autopilot.due():
        try:
            _run_async(autopilot.scheduled_scan(project, revision))
            completed += 1
        except autopilot.Stale:
            continue
        except Exception:
            log.exception("autopilot_scan_failed", project=project)
    return {"completed": completed}
