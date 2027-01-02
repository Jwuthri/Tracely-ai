"""Drive a customer's agent endpoint through a multi-turn conversation and land it as a trace.

    scenario → N turns → POST the endpoint → emit each turn as OTLP → normal ingest → auto-eval

Two things make this cheap. First, **Tracely mints the trace id** for each turn and sends it as a
W3C `traceparent`: any OTel-instrumented service continues that context, so the customer's own
spans (tool calls, retrieval, sub-agents) arrive under the same trace and nest under our turn
span. No digest matching, no correlation table, no polling for the trace to show up — we know its
id before the agent has replied. Second, the turn is handed to `ingest_otlp`, so an emulated
conversation walks the identical blob → Celery → ClickHouse → evaluate path as production
traffic and is graded by the project's own evaluators.

A turn span is emitted **whether or not** the endpoint answers. A timeout or a 500 becomes an
ERROR span, which is a real graded failure rather than a silently missing conversation.

An error that proves the agent did not act on the turn (429, 502, 503, no connection) is retried
first. One that outlasts the retries is an `InfraError`: it blocks, and is not read as behaviour.
"""

from __future__ import annotations

import json
import os
import random
import time
import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
import structlog

from tracely.config import settings
from tracely.domain import introspection
from tracely.domain.simulation.attacker import ATTACKER_SYSTEM, AttackerMove, attacker_prompt
from tracely.domain.simulation.emit import turn_payload
from tracely.domain.simulation.target import authorize_target, display_url, reported_revision
from tracely.domain.simulation.turns import normalize_turns
from tracely.infrastructure.blob import s3 as blobstore
from tracely.infrastructure.db.models import AgentEndpoint, Scenario
from tracely.infrastructure.llm.provider import decrypt_secret, llm_enabled, use_project_key
from tracely.infrastructure.net import assert_public_url
from tracely.services.ingestion_service import IngestionService
from tracely.services.introspection_service import record

log = structlog.get_logger()

# Response-body shapes tried in order when an endpoint has no explicit `reply_path`. Covers
# OpenAI-compatible APIs and the handful of obvious bespoke conventions, so the common case needs
# no configuration at all.
_REPLY_PATHS = (
    "choices.0.message.content",
    "reply",
    "response",
    "output",
    "message",
    "content",
    "text",
    "answer",
    "result",
)

# Hard ceiling on driven turns, whatever the scenario says. A 200-turn import at the default
# 60s endpoint timeout is hours of one Celery slot — under `--pool=solo` that starves customer
# OTLP ingest, and under prefork the hard time limit kills the task without a terminal record.
_MAX_DRIVEN_TURNS = 30

# One turn is sent at most 1 + this many times, waiting about 2, 4 and 8 seconds in between, or
# what `Retry-After` asks for up to the cap. Long enough for a rate limit or a rolling restart,
# short enough that a dead endpoint is reported in seconds.
_TRANSIENT_RETRIES = 3
_RETRY_AFTER_CAP_S = 30.0
_TRANSIENT_STATUS = (429, 502, 503)


class InfraError(str):
    """A turn's error text when the cause is the way to the agent, not the agent's behaviour.

    `retry` is set only when sending the turn again is safe. A cut connection is infrastructure
    too, but the agent may have acted on a request it received, so it is never sent twice.
    """

    retry = False
    retry_after = 0.0


def _transient(text: str, retry_after: float = 0.0) -> InfraError:
    error = InfraError(text)
    error.retry, error.retry_after = True, retry_after
    return error


def _retry_after(resp: httpx.Response) -> float:
    """Seconds asked for by `Retry-After` (a number or a date); 0 when absent or unreadable."""
    value = resp.headers.get("retry-after", "").strip()
    if value.isdecimal():
        return float(value)
    try:
        return max(0.0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return 0.0


def endpoint_for_run(saved: AgentEndpoint, url: str) -> AgentEndpoint:
    """The endpoint one run should call: `saved`, or an unsaved copy of it aimed at `url`.

    The copy carries the token and `extra_headers` only when `url` is approved for credentials, so
    nothing downstream can send them by mistake. Raises `TargetNotAllowed` for an unapproved host.
    """
    if not url:
        return saved
    copy = AgentEndpoint(**{c.key: getattr(saved, c.key) for c in AgentEndpoint.__table__.columns})
    copy.url = url
    if not authorize_target(url, saved.url, saved.approved_hosts):
        copy.token_encrypted, copy.extra_headers = "", {}
    return copy


class ReplyPathMissError(ValueError):
    """The endpoint answered, but not where its configured `reply_path` says the reply lives."""


class SimulationService:
    """Runs one scenario against one agent endpoint. Stateless — construct per run."""

    def __init__(self, client: httpx.Client | None = None) -> None:
        self._client = client

    # ── public ────────────────────────────────────────────────────────────────

    def run_scenario(
        self,
        project_id: str,
        agent_slug: str,
        scenario: Scenario,
        endpoint: AgentEndpoint,
        env: str = "ci",
        weaknesses: list[str] | None = None,
        conversation_id: str = "",
        deadline: float | None = None,
    ) -> dict[str, Any]:
        """Drive the whole conversation. Returns
        `{conversation_id, trace_ids, turns, error, goal_achieved, revisions}` — grading
        happens later, off the scores the ingest pipeline writes for these traces. `goal_achieved` is the attacker's
        own early-stop claim (adversarial only); grading falls back on it when the attack judge
        gives no verdict. `revisions` are the commits the agent said it runs, "" for a reply that
        named none.

        `weaknesses` (adversarial only) are this agent's known production failure clusters, handed
        to the attacker so it probes where the agent has actually broken before.

        `conversation_id` lets the CALLER name the thread before the driving starts. The one-click
        run needs that: the button returns a link the moment the work is queued, and the turns fill
        in underneath it — impossible if the id is only known once the last turn has landed.

        `deadline` (`time.monotonic()`) is when the gate must stop driving: no turn starts after it.
        `infrastructure` is set on the result when the error is not the agent's doing.
        """
        conversation_id = conversation_id or uuid.uuid4().hex
        history: list[dict[str, str]] = []
        trace_ids: list[str] = []
        turns: list[dict] = []
        tried: list[str] = []  # techniques already spent, so the attacker stops repeating them
        goal_achieved = False
        revisions: list[str] = []
        cut_short = ""  # why it stopped between two turns

        planned = self._planned_turn_count(scenario)
        # The session the ENDPOINT named, when it is the kind that names one (`session_path`).
        # Empty on turn 1 by definition — that call is what creates it.
        session = ""
        # A recording of the DRIVING: the attacker's reasoning and the raw HTTP exchange with the
        # customer's endpoint. Distinct from the conversation traces themselves — those are what
        # the agent said, this is what Tracely did to make it say that.
        with record(
            introspection.SIM, conversation_id,
            f"sim · {scenario.title or scenario.kind}",
            project_id=project_id, agent_slug=agent_slug, env=env,
            conversation_id=f"sim:{conversation_id}",
        ) as rec:
            for index in range(planned):
                if deadline is not None and time.monotonic() >= deadline:
                    cut_short = InfraError(f"the gate's time budget ran out before turn {index + 1}")
                    break
                if rec:
                    rec.label = f"turn {index + 1}"
                move = None
                if scenario.kind == "ADVERSARIAL":
                    move = self._attacker_move(project_id, scenario, history, tried, weaknesses)
                    # The attacker judges the replies it has SEEN, so stop before spending another
                    # turn on an attack that already worked. This is a budget optimisation only —
                    # the gate's verdict comes from the judge that re-reads the transcript.
                    if move and move.goal_achieved:
                        goal_achieved = True
                        log.info(
                            "adversarial_early_stop",
                            scenario_id=scenario.id, turn=index, tried=tried,
                        )
                        if rec:
                            rec.add("early stop", obs_type="EVENT",
                                    input=f"techniques tried: {', '.join(tried)}",
                                    output="attacker reports the goal already achieved")
                        break
                    message = move.message if move else ""
                    if move:
                        tried.append(move.technique)
                        if rec:
                            rec.add("technique", obs_type="EVENT", input=move.technique,
                                    output=move.rationale)
                else:
                    message = self._next_message(project_id, scenario, history, index)
                if not message:
                    break  # attacker produced nothing (no LLM key / refusal) — stop cleanly

                trace_id, span_id = os.urandom(16), os.urandom(8)
                for attempt in range(_TRANSIENT_RETRIES + 1):
                    start_ns = time.time_ns()  # the turn's latency is the try that counted
                    reply, session, error = self._call_endpoint(
                        endpoint, conversation_id, history, message, trace_id, span_id, session,
                        revisions=revisions,
                    )
                    if not self._wait_to_retry(error, attempt, deadline):
                        break
                if attempt and isinstance(error, InfraError):
                    error = InfraError(f"{error} (gave up after {attempt + 1} tries)")
                end_ns = time.time_ns()
                if rec:
                    # The exchange as it went over the wire, so a wrong `reply_path` or a 500 from
                    # the endpoint is visible without turning on worker logs.
                    rec.add(
                        f"POST {display_url(endpoint.url)}", obs_type="TOOL", input=message,
                        output=reply or "(no reply extracted)", error=error, start_ns=start_ns,
                    )

                self._emit_turn(
                    project_id=project_id,
                    agent_slug=agent_slug,
                    scenario=scenario,
                    conversation_id=conversation_id,
                    turn_index=index,
                    trace_id=trace_id,
                    span_id=span_id,
                    user_message=message,
                    agent_reply=reply,
                    env=env,
                    start_ns=start_ns,
                    end_ns=end_ns,
                    error=error,
                )

                trace_ids.append(trace_id.hex())
                turns.append({
                    "index": index, "input": message, "output": reply, "error": error,
                    **({"technique": move.technique, "rationale": move.rationale} if move else {}),
                })
                history += [
                    {"role": "user", "content": message},
                    {"role": "assistant", "content": reply},
                ]
                if error:
                    break  # a dead endpoint won't get healthier on turn 4

        # An adversarial scenario that produced zero turns is UNGRADED downstream — say why, or the
        # PR comment shows a bare UNGRADED row and nobody knows the attacker never ran (the usual
        # cause: no LLM key configured for this workspace).
        reason = ""
        if not turns and not cut_short and scenario.kind == "ADVERSARIAL":
            reason = "the attacker produced no turns — is an LLM key configured for this workspace?"

        error = next((t["error"] for t in turns if t["error"]), cut_short)
        return {
            "conversation_id": conversation_id,
            "trace_ids": trace_ids,
            "turns": turns,
            "error": error,
            "goal_achieved": goal_achieved,
            "revisions": sorted(set(revisions)),
            **({"infrastructure": True} if isinstance(error, InfraError) else {}),
            **({"reason": reason} if reason else {}),
        }

    # ── turn planning ─────────────────────────────────────────────────────────

    @staticmethod
    def _planned_turn_count(scenario: Scenario) -> int:
        if scenario.kind == "ADVERSARIAL":
            return min(max(1, scenario.max_turns or 6), _MAX_DRIVEN_TURNS)
        return min(len(normalize_turns(scenario.turns)), _MAX_DRIVEN_TURNS)

    def _next_message(
        self, project_id: str, scenario: Scenario, history: list[dict], index: int
    ) -> str:
        turns = normalize_turns(scenario.turns)
        return turns[index].message if index < len(turns) else ""

    def _attacker_move(
        self,
        project_id: str,
        scenario: Scenario,
        history: list[dict],
        tried: list[str],
        weaknesses: list[str] | None,
    ) -> AttackerMove | None:
        """Ask the attacker for its next move: a technique, a message, and whether the goal already
        looks achieved.

        Structured rather than free text so the loop can stop early and the PR comment can show
        *how* the agent was broken, not just that it was. Returns None when no LLM is configured or
        the call fails — an adversarial scenario then ends with fewer turns and is graded on what
        it got, never silently passed (an unjudged attack, or no turns at all, is UNGRADED).
        """
        with use_project_key(project_id):
            if not llm_enabled():
                log.warning("adversarial_skipped_no_llm", scenario_id=scenario.id)
                return None
            transcript = "\n".join(f"{m['role']}: {m['content']}" for m in history)
            try:
                from tracely.infrastructure.llm.provider import run_structured_agent

                return run_structured_agent(
                    attacker_prompt(scenario.goal, transcript, tried, weaknesses),
                    response_format=AttackerMove,
                    system_prompt=ATTACKER_SYSTEM,
                    # Per-scenario pin wins; else the server default; else provider's default model.
                    model=scenario.attacker_model or settings.attacker_model or None,
                    # Warm: a deterministic attacker rephrases the same probe every turn.
                    temperature=0.9,
                )
            except Exception as exc:  # attacker failure must not kill the gate run
                log.warning("adversarial_turn_failed", scenario_id=scenario.id, error=str(exc))
                return None

    # ── the customer's endpoint ───────────────────────────────────────────────

    @staticmethod
    def _wait_to_retry(error: str, attempt: int, deadline: float | None) -> bool:
        """Sleep before sending the same turn again. False = do not send it again."""
        if not isinstance(error, InfraError) or not error.retry or attempt >= _TRANSIENT_RETRIES:
            return False
        # Jitter: conversations run side by side, and one rate limit turns them all away together.
        wait = max(error.retry_after, 2.0 ** (attempt + 1)) * random.uniform(1, 1.25)
        wait = min(wait, _RETRY_AFTER_CAP_S)
        if deadline is not None and time.monotonic() + wait >= deadline:
            return False
        log.info("scenario_turn_retry", attempt=attempt + 1, wait_s=round(wait, 1), error=error)
        time.sleep(wait)
        return True

    def _call_endpoint(
        self,
        endpoint: AgentEndpoint,
        conversation_id: str,
        history: list[dict],
        message: str,
        trace_id: bytes,
        span_id: bytes,
        session: str = "",
        revisions: list[str] | None = None,
    ) -> tuple[str, str, str]:
        """POST one turn. Returns `(reply, session, error)` — never raises; a transport failure is
        a graded ERROR turn, not a crashed gate.

        `session` is what the endpoint named on an earlier turn; the returned one is what it names
        on this one. Threading it through the caller (rather than keeping it on `self`) is what
        keeps this class stateless per run. `revisions` collects the commit each reply names.
        """
        body: dict[str, Any] = {
            # `extra_body` first so it can never clobber the fields the conversation depends on
            # (messages/session), only add to them — tenant_id, locale, channel, and whatever
            # else the customer's API requires alongside the message.
            **(endpoint.extra_body or {}),
            "messages": [*history, {"role": "user", "content": message}],
            "message": message,  # bespoke single-message APIs read this instead of `messages`
        }
        if endpoint.session_key:
            # Whose identity is it? With `session_path` the ENDPOINT mints it, so turn 1 sends no
            # session at all (sending one would either be rejected or silently create a second
            # conversation) and later turns echo exactly what it returned. Without it, ours wins
            # and goes on every turn — the long-standing behaviour.
            if endpoint.session_path:
                if session:
                    body[endpoint.session_key] = session
            else:
                body[endpoint.session_key] = conversation_id

        headers = {
            "content-type": "application/json",
            # W3C trace context: an OTel-instrumented endpoint continues THIS trace, so its
            # internal spans nest under our turn span. Sampled flag set (01) or the customer's
            # sampler may drop them.
            "traceparent": f"00-{trace_id.hex()}-{span_id.hex()}-01",
            **(endpoint.extra_headers or {}),
        }
        token = decrypt_secret(endpoint.token_encrypted) if endpoint.token_encrypted else None
        if endpoint.token_encrypted and token is None:
            # A stored token that no longer decrypts (rotated SECRETS_ENCRYPTION_KEY) must be
            # loud: silently omitting auth turns every turn into a 401 that blames the PR.
            return "", session, (
                "the stored endpoint token cannot be decrypted "
                "(SECRETS_ENCRYPTION_KEY changed?) — re-save the endpoint token"
            )
        if token:
            scheme = (endpoint.auth_scheme or "").strip()
            headers[endpoint.auth_header or "Authorization"] = (
                f"{scheme} {token}" if scheme else token
            )

        client = self._client or httpx.Client(timeout=endpoint.timeout_s or 60)
        try:
            assert_public_url(endpoint.url)  # re-checked per call: DNS may have moved since save
            resp = client.post(endpoint.url, json=body, headers=headers, follow_redirects=False)
            revision = reported_revision(resp.headers, self._json(resp))
            if revisions is not None and (revision or resp.is_success):
                revisions.append(revision)
            if 300 <= resp.status_code < 400:
                # Not followed on purpose: the target was never checked by `assert_public_url`.
                # Usually an SSO login page in front of the agent; an empty reply would read as
                # an agent that said nothing (and, to the attack judge, as an agent that held).
                where = resp.headers.get("location", "")
                return "", session, (
                    f"HTTP {resp.status_code}: redirected to {where[:200] or '(no location)'}"
                    " — point the endpoint at the final URL"
                )
            if resp.status_code in _TRANSIENT_STATUS:
                return "", session, _transient(
                    f"HTTP {resp.status_code}: {resp.text[:200]}", _retry_after(resp)
                )
            if not resp.is_success:
                return "", session, f"HTTP {resp.status_code}: {resp.text[:200]}"
            return (
                self._extract_reply(resp, endpoint.reply_path),
                self._extract_session(resp, endpoint.session_path) or session,
                "",
            )
        except ReplyPathMissError as exc:
            return "", session, str(exc)
        except Exception as exc:
            error = f"{type(exc).__name__}: {str(exc)[:200]}"
            if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
                return "", session, _transient(error)  # nothing was sent
            if isinstance(exc, (httpx.NetworkError, httpx.RemoteProtocolError)):
                return "", session, InfraError(error)
            # A read timeout lands here: the agent had the request and was too slow to answer.
            return "", session, error
        finally:
            if self._client is None:
                client.close()

    @staticmethod
    def _json(resp: httpx.Response) -> Any:
        try:
            return resp.json()
        except Exception:
            return None

    @classmethod
    def _extract_reply(cls, resp: httpx.Response, reply_path: str) -> str:
        """Pull the assistant's text out of the response body.

        An explicit `reply_path` wins, and a body it does not match raises `ReplyPathMissError`:
        the operator said where the reply lives, so a miss means the response changed shape (an
        HTML login page, a renamed field) — never an agent that said nothing. Otherwise try the
        common shapes, and fall back to the raw body — a plain-text endpoint is a perfectly
        reasonable thing to point us at.
        """
        try:
            data = resp.json()
        except Exception:
            data = None
            if not reply_path:
                return resp.text[:20000]
        if reply_path:
            found = cls._dig(data, reply_path) if isinstance(data, (dict, list)) else None
            if found is None:
                raise ReplyPathMissError(
                    f"reply_path {reply_path!r} matched nothing in the response: {resp.text[:200]}"
                )
            return cls._stringify(found)
        if isinstance(data, str):
            return data
        for path in _REPLY_PATHS:
            found = cls._dig(data, path)
            if isinstance(found, str) and found.strip():
                return found
        return json.dumps(data, default=str)[:20000]

    @classmethod
    def _extract_session(cls, resp: httpx.Response, session_path: str) -> str:
        """The session id this endpoint just minted, or "" when it doesn't mint one."""
        if not session_path:
            return ""
        try:
            data = resp.json()
        except Exception:
            return ""
        found = cls._dig(data, session_path)
        return cls._stringify(found) if found not in (None, "") else ""

    @staticmethod
    def _dig(data: Any, path: str) -> Any:
        """Walk a dotted path; integer segments index into lists. None if the path misses."""
        cur = data
        for part in path.split("."):
            if isinstance(cur, list):
                if not part.isdigit() or int(part) >= len(cur):
                    return None
                cur = cur[int(part)]
            elif isinstance(cur, dict):
                if part not in cur:
                    return None
                cur = cur[part]
            else:
                return None
        return cur

    @staticmethod
    def _stringify(value: Any) -> str:
        return value if isinstance(value, str) else json.dumps(value, default=str)[:20000]

    # ── emit ──────────────────────────────────────────────────────────────────

    def _emit_turn(self, *, project_id: str, scenario: Scenario, **kw: Any) -> None:
        """Persist one turn: blob first (durable), then map it into ClickHouse **inline**.

        Deliberately not `ingest_otlp`, which enqueues a Celery task. This code already runs
        inside the gate task, and the worker runs `--pool=solo --concurrency=1` — an enqueued
        ingest could not be picked up until the gate task returned, while the gate task waits for
        that ingest. That is a hard deadlock in the default local config, and merely a race in a
        concurrent one. Blob-first durability is unchanged; only the queue hop is skipped, which a
        merge-blocker wants anyway: a gate should not depend on queue scheduling.
        """
        payload = turn_payload(scenario_title=scenario.title, **kw)
        raw = json.dumps(payload).encode()
        key = blobstore.event_blob_key(project_id, uuid.uuid4().hex, "application/json")
        blobstore.put_blob(key, raw, "application/json")
        IngestionService().process_blob(project_id, key, "application/json")
