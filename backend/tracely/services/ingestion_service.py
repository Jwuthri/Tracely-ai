"""Ingestion service: the OTLP → blob → enqueue producer side AND the worker-side
"read blob, map, persist" pipeline.

The class wraps the worker-side stages (`process_blob`) so each step is named and testable;
`ingest_otlp` stays as a module-level function for the FastAPI router (it has nothing to do
with a long-lived service object — it's one fire-and-forget action).
"""

from __future__ import annotations

import json
import time
import uuid
from collections import defaultdict

import structlog

from tracely.config import settings
from tracely.domain.cost import cost_details
from tracely.infrastructure.blob import s3 as blobstore
from tracely.infrastructure import spans
from tracely.infrastructure.db import repositories
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.llm.provider import resolve_cache_rate, resolve_rate
from tracely.otel.usage import CACHE_READ_KEY, CACHE_WRITE_KEY
from tracely.infrastructure.registry import agents as registry
from tracely.otel import decode_request, events_from_request
from tracely.services.audit_traffic import file_audit_spans

log = structlog.get_logger()


def ingest_otlp(project_id: str, content_type: str, raw: bytes, live: bool) -> str:
    """Blob-first ingestion entry: upload the raw OTLP body to S3, then enqueue the worker.

    Mirrors Langfuse `processEventBatch`: nothing is queued unless the blob is durable.
    """
    # Local import: avoids a circular path through `workers.tasks -> celery_app -> include`.
    from tracely.workers.tasks import ingest_otlp_blob

    from tracely.services.selfcheck_service import LAST_ACCEPT_KEY, stamp

    batch_id = uuid.uuid4().hex
    key = blobstore.event_blob_key(project_id, batch_id, content_type)
    blobstore.put_blob(key, raw, content_type or "application/x-protobuf")
    enqueued_at = time.time()
    ingest_otlp_blob.delay(project_id, key, content_type or "")
    if live:
        stamp(LAST_ACCEPT_KEY, enqueued_at)
    return batch_id


def _sample_ids(events: list[dict]) -> set[str]:
    from tracely.services import milestones

    return {
        e["trace_id"] for e in events
        if e.get("scope_name") == "tracely.simulation" or milestones.is_sample([e])
    }


class IngestionService:
    """Worker-side pipeline: blob → events → registry resolve → span-store insert → schedule
    online eval. Called from the `ingest_otlp_blob` Celery task."""

    def process_blob(self, project_id: str, key: str, content_type: str) -> dict:
        raw = blobstore.get_blob(key)
        events = events_from_request(decode_request(raw, content_type), project_id)
        if not events:
            return {"events": 0, "trace_ids": []}
        file_audit_spans(project_id, events)

        # agent-less traces -> fallback agent (inherits within a trace)
        self._attribute_default_agent(events)
        rates = self._resolve_registry_ids(project_id, events)
        self._attach_costs(events, rates)
        # user-declared agent catalog (SDK `tracely.agents`) -> Postgres, stripped from ClickHouse
        self._extract_agent_definitions(project_id, events)
        self._fill_agents_workflow_root(project_id, events)

        written = spans.insert_events(events)

        trace_ids = sorted({ev.get("trace_id") for ev in events if ev.get("trace_id")})
        # Recordings of Tracely's own work (an evaluation, a scenario run) are reported separately
        # so the caller never schedules evaluation for them: grading an eval run would record
        # another eval run, and so on without end. See `domain/introspection.py`.
        internal = sorted({
            ev.get("trace_id") for ev in events
            if ev.get("trace_id") and ev.get("internal_kind")
        })
        log.info("ingested", project_id=project_id, key=key, events=len(events))
        real = [ev for ev in events if ev.get("trace_id") and not ev.get("internal_kind")]
        if real and written:
            from tracely.services.selfcheck_service import LAST_WRITE_KEY, stamp

            # Record the server time only after a successful insert. Exporters
            # can be clock-skewed or backfill days of spans in one request.
            samples = _sample_ids(real)
            if any(e.get("span_id") and e["trace_id"] not in samples for e in real):
                stamp(LAST_WRITE_KEY)
            self._milestone_first_trace(project_id, real, samples)
        return {
            "events": len(events),
            "trace_ids": list(trace_ids),
            "internal_trace_ids": list(internal),
            # the threads these spans belong to — the worker re-arms each one's debounce, so a
            # thread pass never grades a turn whose spans are still arriving. A trace with no
            # conversation id is its own thread (`evaluate_trace`: thread_id = trace_id), and its
            # trace id goes in even when the batch also names a conversation: a trace whose
            # conversation id rides on some spans only is graded under whichever it settles on.
            "thread_ids": sorted(
                {ev["conversation_id"] for ev in real if ev.get("conversation_id")}
                | {ev["trace_id"] for ev in real}
            ),
        }

    # ── internals ─────────────────────────────────────────────────────────────

    @staticmethod
    def _fill_agents_workflow_root(project_id: str, events: list[dict]) -> None:
        """OpenAI Agents SDK (OpenInference instrumentation): its trace root — the "Agent
        workflow" span — records NO input and NO output, so the turn has no user message and no
        answer, and nothing can grade it. That SDK defines a run's input as the items its first
        model call receives and its final output as the last model response, so the root is
        filled with exactly those: the input of the trace's first GENERATION, the output of its
        last. Only for that framework's empty root, never anything else, and marked
        `tracely.io_source = derived:openai-agents` so the derivation is visible, not silent.

        The model spans end (and are exported) before the root, so they are usually already in
        ClickHouse when the root's batch arrives; spans in the same batch count too."""
        roots = [
            ev for ev in events
            if not ev.get("parent_span_id") and ev.get("name") == "Agent workflow"
            and (ev.get("metadata") or {}).get("openinference.span.kind") == "AGENT"
            and not ev.get("input") and not ev.get("output")
        ]
        if not roots:
            return
        for root in roots:
            tid = root.get("trace_id")
            gens = [ev for ev in events if ev.get("trace_id") == tid and ev.get("type") == "GENERATION"]
            try:
                rows = _stored_generations(project_id, tid)
            except Exception:  # noqa: BLE001 — a missing fill must never fail ingestion
                rows = []  # the batch's own model spans still count
            gens += [{"input": i, "output": o, "start_time": st} for i, o, st in rows]
            gens = sorted((g for g in gens if g.get("start_time") is not None), key=lambda g: g["start_time"])
            first_in = next((g["input"] for g in gens if g.get("input")), None)
            last_out = next((g["output"] for g in reversed(gens) if g.get("output")), None)
            if first_in or last_out:
                root["input"], root["output"] = first_in, last_out
                root.setdefault("metadata", {})["tracely.io_source"] = "derived:openai-agents"

    @staticmethod
    def _milestone_first_trace(
        project_id: str, events: list[dict], samples: set[str] | None = None
    ) -> None:
        """`first_trace_received` — from a confirmed span-store insert, not from a request."""
        try:
            from tracely.infrastructure.db.engine import SyncSessionLocal
            from tracely.services import milestones

            # One OTLP batch can carry several traces. A sample tag on any span marks
            # its whole trace, but must not hide a separate live trace in the same batch.
            if samples is None:
                samples = _sample_ids(events)
            first = next((e for e in events if e["trace_id"] not in samples), events[0])
            with SyncSessionLocal() as s:
                milestones.record(
                    s, project_id, "first_trace_received",
                    sample=first["trace_id"] in samples, integration=milestones.integration_of([first]),
                    meta={"trace_id": first["trace_id"], "agent_id": first.get("agent_id")},
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("milestone_first_trace_failed", error=str(exc))

    @staticmethod
    def _attach_costs(events: list[dict], rates: dict | None = None) -> None:
        """Derive each span's `cost_details` from its model + token counts.

        Keep explicit per-call prices, including zero. Estimate only missing amounts.
        Doing it at ingest (rather than in the reader) is what lets ClickHouse aggregate spend per
        day, per agent and per gate — those all read `arraySum(mapValues(cost_details))`, which
        was summing an always-empty map to a hard zero.

        Fall back to the workspace's per-model rate when the catalog lacks pricing.
        A missing rate leaves the call unpriced. Previously ingested calls stay unchanged.

        Lives here rather than in `otel/span_mapper` on purpose: the mapper is a serialization
        rule over the wire format, and pricing is a policy that changes on its own schedule.
        """
        for ev in events:
            if ev.get("cost_details") or not ev.get("usage_details"):
                continue
            model = str(ev.get("model_id") or "")
            if model:
                md = ev.get("metadata") or {}
                cache = {
                    "read": int(md.get(CACHE_READ_KEY) or 0),
                    "write": int(md.get(CACHE_WRITE_KEY) or 0),
                }
                rate = resolve_rate(model)
                fallback = (rates or {}).get(model)
                if fallback and not (rate and any(rate)):
                    # Never override a reported amount or known catalog price. No cache
                    # discount is assumed for a private model. Keep Decimal(18,12) safe.
                    custom = cost_details((fallback["input"], fallback["output"]), ev["usage_details"])
                    if custom and all(0 <= v < 1_000_000 for v in custom.values()):
                        ev["cost_details"] = custom
                    continue
                ev["cost_details"] = cost_details(
                    rate,
                    ev.get("usage_details"),
                    cache,
                    resolve_cache_rate(model) if any(cache.values()) else None,
                )

    @staticmethod
    def _attribute_default_agent(events: list[dict]) -> None:
        """Decide which registry agent each trace belongs to — the dimension gates, clusters,
        regression cases and scenarios are scoped by.

        A trace that declares a TENANT (`tracely.tenant.id` — one codebase serving many
        customers / workspaces / bots) belongs to that tenant, and so does EVERY span in it: the
        tenant is what gets registered and what every agent-scoped read sees. The spans' own
        `agent=` labels ("supervisor", "billing") stay in metadata untouched, so the per-span Agent
        column still shows who did each step; they just never register agents of their own.

        Without a tenant, the older rule: an agent-less span inherits the trace's agent (its
        app-root's, else any sibling's) and only a trace with no agent anywhere gets the configured
        default. Either way an inherited slug is mirrored into metadata under
        `tracely.agent.id.inherited`, NOT `tracely.agent.id`: the Agent column must be able to tell
        a slug the span declared from a trace-wide back-fill."""
        default_slug = settings.default_agent_slug
        if not default_slug:
            return
        by_trace: dict[str, list[dict]] = defaultdict(list)
        for ev in events:
            by_trace[ev.get("trace_id")].append(ev)
        for evs in by_trace.values():
            # A recording of Tracely's own work was produced by no agent, so there is nothing to
            # fall back to: attributing it to `default` both lies in the Agent column and files
            # the product's own runs under a customer agent.
            if any(e.get("internal_kind") for e in evs):
                continue
            root = next((e for e in evs if e.get("is_app_root")), None)
            tenant = (root.get("tenant_slug") if root else "") or next(
                (e.get("tenant_slug") for e in evs if e.get("tenant_slug")), ""
            )
            if tenant:
                for e in evs:
                    if not e.get("agent_slug"):
                        e.setdefault("metadata", {})["tracely.agent.id.inherited"] = tenant
                    e["agent_slug"] = tenant
                continue
            trace_agent = (
                (root.get("agent_slug") if root else "")
                or next((e.get("agent_slug") for e in evs if e.get("agent_slug")), "")
                or default_slug
            )
            for e in evs:
                if not e.get("agent_slug"):
                    e["agent_slug"] = trace_agent
                    e.setdefault("metadata", {})["tracely.agent.id.inherited"] = trace_agent

    @staticmethod
    def _extract_agent_definitions(project_id: str, events: list[dict]) -> None:
        """Pull the user-declared agent catalog (`tracely.agents`, JSON) off the spans and upsert it
        per conversation into Postgres `conversation_agents`. The attribute is STRIPPED from every
        span's metadata so the (potentially large) catalog isn't duplicated into ClickHouse. Latest
        write wins per thread; malformed JSON is ignored. Best-effort — never blocks ingest."""
        by_thread: dict[str, list] = {}
        for ev in events:
            meta = ev.get("metadata")
            if not meta:
                continue
            raw = meta.pop("tracely.agents", None)  # strip even if we can't parse it
            if not raw:
                continue
            try:
                agents = json.loads(raw) if isinstance(raw, str) else raw
            except (ValueError, TypeError):
                continue
            if isinstance(agents, list) and agents:
                thread = ev.get("conversation_id") or ev.get("trace_id") or ""
                if thread:
                    by_thread[thread] = agents  # last span wins (all carry the same catalog)
        if not by_thread:
            return
        try:
            with SyncSessionLocal() as session:
                for thread, agents in by_thread.items():
                    repositories.conversation_agents_upsert(
                        session, project_id, thread_id=thread, agents=agents
                    )
        except Exception as exc:  # never fail ingest on the optional catalog
            log.warning("conversation_agents_upsert_failed", project_id=project_id, error=str(exc))

    @staticmethod
    def _resolve_registry_ids(project_id: str, events: list[dict]) -> dict:
        """Resolve `agent_slug` → registry UUID (and `agent_version_ref` → UUID), then strip
        helper keys so they don't get written to ClickHouse."""
        with SyncSessionLocal() as session:
            rates = {}
            if any(e.get("usage_details") and not e.get("cost_details") for e in events):
                project = repositories.project_get(session, project_id)
                if project:
                    rates = project.model_rates or {}
            slug_to_id: dict[str, str] = {}
            for ev in events:
                slug = ev.pop("agent_slug", "")
                ver = ev.pop("agent_version_ref", "")
                ev.pop("tenant_slug", "")  # folded into agent_slug above; never a column
                if slug:
                    if slug not in slug_to_id:
                        slug_to_id[slug] = registry.upsert_agent(session, project_id, slug)
                    ev["agent_id"] = slug_to_id[slug]
                    if ver:
                        ev["agent_version_id"] = registry.upsert_agent_version(
                            session, slug_to_id[slug], ver
                        )
            return rates


def _stored_generations(project_id: str, trace_id: str) -> list[tuple]:
    """`(input, output, start_time)` of the trace's GENERATION spans already in the span store."""
    return spans.TraceReader().trace_generations(project_id, trace_id)
