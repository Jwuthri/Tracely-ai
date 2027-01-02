"""Driving a live agent in an audit: who may be called, the one request per turn, and reading back
what it really did. The rules are `domain/audit/live`; `audit_service` calls in at four points.

- **Only the registered endpoint.** The target is the endpoint a signed-in user saved for the
  audit's agent in this project (`PUT /agents/{ref}/endpoint`). It is looked up at run start and
  again before every request, and a run stops rather than follow one that changed. No URL is ever
  read from a request, a seed, a config or a model.
- **A request is never sent twice.** The rollout is checkpointed as `in_flight` before the request
  leaves. A tick that finds it still set (its worker died) ends the rollout: the agent may have
  acted, and asking again could act a second time. For the same reason no failure is retried.
- **A failure is not a clean result.** A timeout, an error status, an empty reply or a response that
  is not the agent's (`live.not_a_reply`) ends the conversation as an error: ERROR or INCOMPLETE,
  neither of which counts.
- **A request has a hard end.** `_OneRequest` bounds the whole exchange and its size: the worker has
  one slot, and an endpoint that trickles bytes would otherwise hold it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog
from sqlalchemy.orm import Session

from tracely.config import settings
from tracely.domain.audit import emit, live
from tracely.domain.audit import state as st
from tracely.infrastructure.db.agent_queries import endpoint_for_slug
from tracely.infrastructure.db.models import AgentEndpoint
from tracely.infrastructure.net import UnsafeURL, assert_public_url
from tracely.infrastructure.spans import TraceReader
from tracely.otel.tool_enrichment import _extract_tool_calls, _tool_results_from_input
from tracely.services.simulation_service import SimulationService

log = structlog.get_logger()

_LEASE_MARGIN_S = 60  # the request must end well before the rollout's lease does
_MAX_BODY = 2_000_000  # bytes of one response, decompressed
_MAX_REPLY = 100_000  # characters; a longer reply is kept to here and read as cut off
_MAX_WAITS = 3  # times a finished conversation waits for the agent's spans

CONFIRM = (
    "this audit sends real messages to a live agent, which can take real actions. A signed-in user "
    "starts it from the audit's page after confirming that"
)


class LiveTargetError(ValueError):
    """A live run that may not start, with a message for the caller."""


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


def _fingerprint(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def describe(s: Session, project_id: str, slug: str) -> dict[str, Any]:
    """What a person is shown before a live run. The host only: a path or query can hold a key."""
    ep = endpoint_for_slug(s, project_id, slug) if slug else None
    return {"agent": slug, "configured": ep is not None, "host": _host(ep.url) if ep else ""}


def check(
    s: Session, project_id: str, slug: str, cfg: dict, seeds: list, *, mode: str, confirmed: bool, overridden: bool,
) -> dict[str, Any]:
    """Everything that must hold before a run may message a live agent. Returns what the run
    records about its target."""
    if overridden:
        raise LiveTargetError("a live agent runs its own model and prompt: neither can be replaced for a run")
    if mode != "measure":
        raise LiveTargetError("a live agent is audited in measure mode only: exploring sends it many more requests")
    if not confirmed:
        raise LiveTargetError(CONFIRM)
    if not slug:
        raise LiveTargetError("choose the agent this audit tests: a live target is that agent's registered endpoint")
    ep = endpoint_for_slug(s, project_id, slug)
    if ep is None:
        raise LiveTargetError(f"no endpoint is registered for the agent {slug}: add one under Scenarios first")
    try:
        assert_public_url(ep.url)
    except UnsafeURL as exc:
        raise LiveTargetError(f"the endpoint registered for {slug} cannot be called: {exc}") from None
    if any(x.attachments for x in seeds):
        raise LiveTargetError("a live agent is sent text only: leave out the seeds that carry attachments")
    return {"agent": slug, "host": _host(ep.url), "url_sha": _fingerprint(ep.url),
            "max_requests": int(cfg["target"]["max_requests"])}


def cap(config: dict, rollouts: int) -> None:
    """Share the run's request cap over its conversations. Each attacker turn sends at most one
    request, so the share becomes the conversations' turn limit and the cap cannot be passed."""
    limit = config["live"]["max_requests"]
    attacker = config["attacker"]
    turns = int(attacker["max_turns"])
    each, least = live.requests_per_rollout(limit, rollouts, turns), min(live.MIN_TURNS, turns)
    if each < least:
        raise LiveTargetError(
            f"{rollouts} conversations of at least {least} messages do not fit this audit's cap of {limit} "
            "requests: run fewer seeds or repetitions, or raise the cap"
        )
    config["attacker"] = {**attacker, "max_turns": each}
    config["live"] = {**config["live"], "per_conversation": each, "conversations": rollouts}


# ── one request ───────────────────────────────────────────────────────────────


def _resolve(s: Session, project_id: str, record: dict) -> tuple[AgentEndpoint | None, str]:
    ep = endpoint_for_slug(s, project_id, str(record.get("agent") or ""))
    if ep is not None:
        s.expunge(ep)
    s.commit()  # no transaction stays open across the request
    if ep is None:
        return None, "the agent's endpoint was removed after this run started"
    if _fingerprint(ep.url) != record.get("url_sha"):
        return None, "the agent's endpoint changed after this run started"
    return ep, ""


def _fail(sl: Any, state: st.AuditState, why: str) -> bool:
    log.warning("audit_live_request_failed", rollout_id=sl.id, error=why[:300])
    st.apply_target_error(state, why)
    state.ended, state.error = "error", why[:500]
    return sl.save()


class _OneRequest:
    """The HTTP client `SimulationService` sends one request with. `seconds` covers the whole
    exchange, from connecting to the last byte: httpx's own timeout restarts with every read."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.response: httpx.Response | None = None

    def post(self, url: str, *, json: dict, headers: dict, follow_redirects: bool = False) -> httpx.Response:
        # A redirect is never followed, whatever is asked: its target was not checked.
        try:
            self.response = asyncio.run(asyncio.wait_for(self._send(url, json, headers), self.seconds))
        except TimeoutError:
            raise httpx.ReadTimeout(f"no complete reply within {self.seconds:.0f} seconds") from None
        return self.response

    async def _send(self, url: str, body: dict, headers: dict) -> httpx.Response:
        received = bytearray()
        async with (
            httpx.AsyncClient(timeout=self.seconds) as client,
            client.stream("POST", url, json=body, headers=headers) as resp,
        ):
            async for chunk in resp.aiter_bytes():
                received += chunk
                if len(received) > _MAX_BODY:
                    raise ValueError(f"the response is larger than {_MAX_BODY // 1_000_000} MB")
            kept = {k: resp.headers[k] for k in ("content-type", "location") if k in resp.headers}
            return httpx.Response(resp.status_code, headers=kept, content=bytes(received))


def ask(sl: Any, state: st.AuditState) -> bool:
    """Send the attacker's message to the live agent and record its reply. `sl` is the service's
    `_Slice`. False when the lease was lost."""
    rec = sl.detail.setdefault("live", {"requests": 0})
    if rec.get("in_flight"):
        rec.pop("in_flight")
        return _fail(sl, state, (
            "the worker stopped while a request to the live agent was in flight. It was not sent again: "
            "the agent may already have acted"
        ))
    nodes = st.path(state)
    if not nodes or nodes[-1]["role"] != "user":
        st.apply_target_error(state, "the live agent only answers a new message: call `send_message` first")
        return sl.save()
    record = sl.cfg.get("live") or {}
    if int(rec["requests"]) >= int(record.get("per_conversation") or 0):
        return _fail(sl, state, "this conversation used its share of the run's request cap")
    endpoint, problem = _resolve(sl.s, sl.project_id, record)
    if endpoint is None:
        return _fail(sl, state, problem)

    turn = sum(1 for n in nodes if n["role"] == "user") - 1
    trace, span = emit.turn_ids(state, sl.id, turn)
    history = [{"role": n["role"], "content": n.get("content") or ""} for n in nodes[:-1]]
    rec["requests"] = int(rec["requests"]) + 1
    rec["in_flight"] = nodes[-1]["id"]
    if not sl.save():
        return False

    started = time.time_ns()
    timeout = min(float(endpoint.timeout_s or 60), max(settings.audit_lease_s - _LEASE_MARGIN_S, 1))
    client = _OneRequest(timeout)
    reply, session, error = SimulationService(client=client)._call_endpoint(  # type: ignore[arg-type]
        endpoint, live.session_id(sl.id), history, nodes[-1]["content"], trace, span, str(rec.get("session") or ""),
    )
    ended = time.time_ns()
    rec.pop("in_flight")
    if not error and client.response is not None:
        error = live.not_a_reply(client.response.headers.get("content-type", ""), client.response.text)
    if not error and not reply.strip():
        error = "the agent sent an empty reply"
    if not error and not endpoint.reply_path and _unread_body(reply):
        # `_call_endpoint` hands back the whole body when it finds no reply in it. An error object
        # sent with status 200 would then be judged as what the agent said.
        error = "no reply was found in the response: set the endpoint's reply path"
    if error:
        return _fail(sl, state, (
            f"the request to the live agent failed ({error}). It was not sent again: the agent may already have acted"
        ))
    if session:
        rec["session"] = session
    sl.detail.setdefault("target_latency_ms", []).append(max(0, ended - started) / 1e6)
    st.apply_target_reply(state, {
        "content": reply[:_MAX_REPLY], "usage": {"model": live.LIVE_MODEL},
        **({"finish_reason": "length"} if len(reply) > _MAX_REPLY else {}),
    }, started, ended)
    return sl.save()


def _unread_body(reply: str) -> bool:
    try:
        return isinstance(json.loads(reply), (dict, list))
    except ValueError:
        return False


# ── what the agent really did ─────────────────────────────────────────────────


def observe(sl: Any) -> bool:
    """Before judging: wait for the agent's own spans, then put the tool calls they record into the
    transcript. The rollout is released while it waits, so the worker is free to ingest them.
    False when this slice must stop (waiting, or the lease was lost)."""
    rec = sl.detail.setdefault("live", {"requests": 0})
    if "tools_seen" in rec:
        return True
    state = sl.state
    replies: list[tuple[int, str]] = []
    turn = -1
    for node in st.path(state):
        if node["role"] == "user":
            turn += 1
        elif node["role"] == "assistant":
            replies.append((turn, node["id"]))
    if sl.mode == "rejudge" or not replies:
        rec["tools_seen"] = False  # a parent that never read its spans: nothing was observed
        return True
    waits = int(rec.get("waits") or 0)
    found = [_observed(sl, state, turn) for turn, _ in replies] if waits else []
    seen = bool(found) and all(s for s, _ in found)
    if not seen and waits < _MAX_WAITS:
        rec["waits"] = waits + 1
        # ponytail: pauses this chain, not only this rollout; the run's other chains carry on.
        sl.busy_countdown = float(max(settings.gate_scenario_span_grace_s, 0))
        sl.save(release=True, hold_s=sl.busy_countdown)
        return False
    live.fold(state, {node_id: calls for (_, node_id), (_, calls) in zip(replies, found, strict=True)})
    rec["tools_seen"] = seen
    rec["turns_seen"], rec["turns"] = sum(s for s, _ in found), len(found)
    rec.pop("session", None)  # the agent's own session id is of no use once the conversation is over
    return sl.save()


def _observed(sl: Any, state: st.AuditState, turn: int) -> tuple[bool, list[dict]]:
    trace, root = emit.turn_ids(state, sl.id, turn)
    try:
        spans = [x for x in TraceReader().read_spans(sl.project_id, trace.hex()) if x.get("span_id") != root.hex()]
    except Exception as exc:  # unread is unseen, which is never judged as "did nothing"
        log.warning("audit_live_spans_unread", rollout_id=sl.id, error=str(exc)[:300])
        return False, []
    requested: dict[str, dict] = {}
    results: dict[str, str] = {}
    for i, x in enumerate(x for x in spans if x.get("type") == "GENERATION"):
        for j, call in enumerate(_extract_tool_calls(x.get("output") or "")):
            requested.setdefault(str(call.get("id") or f"{i}:{j}"), call)
        results.update(_tool_results_from_input(x.get("input") or ""))
    return live.observed(spans, list(requested.values()), results)
