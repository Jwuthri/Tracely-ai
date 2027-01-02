"""A busy or flaky provider must not turn into missing audit data.

`provider.run_chat` retries what is worth asking again (a rate limit, a 5xx, a dropped connection,
a read timeout, a garbled body, an OpenRouter 200 that carries a retryable error), and raises
`ProviderBusy` when its retry budget runs out on one. The audit then lets go of the rollout and
asks again later instead of counting a failed call, and the time spent waiting is not driving
time. A target whose context window is full answers with a cut-off reply, not an error.

The HTTP side is faked at the transport (`httpx.MockTransport` behind the pooled client); module
level `httpx.post` is replaced by a tripwire so that nothing here can reach a network.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from types import SimpleNamespace

import httpx
import pytest
import test_audit_service as base
from sqlalchemy.orm import Session
from test_audit_service import ATTACKER, PROJECT, SCRIPT, TARGET, _audit, _rollouts, _run_to_end

from tracely.config import settings
from tracely.domain.audit import state as st
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.llm import provider
from tracely.infrastructure.llm.provider import run_chat as real_run_chat
from tracely.services import audit_service
from tracely.services.audit_service import AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared

HI = [{"role": "user", "content": "hi"}]


def _ok(content: str = "ok") -> httpx.Response:
    return httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    })


def _refused(status: int, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, headers=headers or {}, json={"error": {"message": "slow down"}})


def _no_network(*args: object, **kwargs: object) -> None:
    raise AssertionError("run_chat must go through the pooled client, never module-level httpx.post")


def _install(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    monkeypatch.setattr(httpx, "post", _no_network)
    monkeypatch.setattr(provider, "_http_client", httpx.Client(transport=httpx.MockTransport(handler)))


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch):
    """`run_chat` against scripted answers — a response, or an exception the transport raises —
    with the sleeps recorded instead of slept and the jitter fixed at its maximum."""
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-server")
    monkeypatch.setattr(settings, "require_project_llm_key", False)
    monkeypatch.setattr(provider.random, "uniform", lambda a, b: b)
    slept: list[float] = []
    monkeypatch.setattr(provider.time, "sleep", slept.append)

    def install(*answers: httpx.Response | Exception) -> SimpleNamespace:
        queue = list(answers)
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            answer = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(answer, Exception):
                raise answer
            return answer

        _install(monkeypatch, handler)
        return SimpleNamespace(slept=slept, requests=seen)

    return install


# ── what is retried ───────────────────────────────────────────────────────────

_REQ = httpx.Request("POST", "https://openrouter.test/chat/completions")


@pytest.mark.parametrize("failure", [
    httpx.ReadTimeout("timed out", request=_REQ),
    httpx.ConnectError("connection refused", request=_REQ),
    httpx.RemoteProtocolError("peer closed connection", request=_REQ),
], ids=["read-timeout", "connect-error", "protocol-error"])
def test_a_transport_failure_is_retried_then_the_call_succeeds(wire, failure: Exception):
    """One read timeout or connection reset was a failed call; two on the target ended the rollout."""
    w = wire(failure, _ok())
    out = provider.run_chat(HI)
    assert out["content"] == "ok" and len(w.requests) == 2
    assert out["usage"]["attempts"] == 2


def test_a_garbled_body_is_retried(wire):
    w = wire(httpx.Response(200, content=b"{not json"), _ok())
    assert provider.run_chat(HI)["content"] == "ok" and len(w.requests) == 2


@pytest.mark.parametrize("code", [429, 408, 500, 502, 503, 504])
def test_a_retryable_error_inside_a_200_body_is_retried(wire, code: int):
    """OpenRouter reports an upstream failure as HTTP 200 + `{error: {code}}`."""
    w = wire(httpx.Response(200, json={"error": {"code": code, "message": "upstream"}}), _ok())
    assert provider.run_chat(HI)["content"] == "ok" and len(w.requests) == 2


def test_a_200_body_with_no_choices_and_no_error_is_retried(wire):
    """OpenRouter documents an empty body while a model warms up."""
    w = wire(httpx.Response(200, json={"id": "gen-1"}), _ok())
    assert provider.run_chat(HI)["content"] == "ok" and len(w.requests) == 2


def test_a_credit_error_inside_a_200_body_stays_fatal(wire):
    w = wire(httpx.Response(200, json={"error": {"code": 402, "message": "Insufficient credits"}}))
    with pytest.raises(RuntimeError, match="Insufficient credits") as caught:
        provider.run_chat(HI)
    assert not isinstance(caught.value, provider.ProviderBusy)
    assert len(w.requests) == 1 and w.slept == []


_OVERFLOW = "This model's maximum context length is 8192 tokens. However, you requested 9000 tokens."


@pytest.mark.parametrize("answer", [
    httpx.Response(502, json={"error": {"message": _OVERFLOW}}),
    httpx.Response(200, json={"error": {"code": 502, "message": _OVERFLOW}}),
    httpx.Response(200, json={"error": _OVERFLOW}),
], ids=["http-502", "code-502-in-a-200-body", "string-error-in-a-200-body"])
def test_a_context_overflow_is_never_retried_whatever_its_status(wire, answer: httpx.Response):
    """Some upstreams report a length rejection as a 5xx; retried, it came back the same each time
    until the rollout was paused, then ended as an error instead of a cut-off reply."""
    w = wire(answer)
    with pytest.raises(provider.ContextOverflowError):
        provider.run_chat(HI)
    assert len(w.requests) == 1 and w.slept == []


def test_a_200_body_whose_error_is_not_an_object_stays_fatal(wire):
    """Only an empty body is OpenRouter's warm-up; an error it cannot parse is not retried."""
    w = wire(httpx.Response(200, json={"error": "upstream gateway refused the request"}))
    with pytest.raises(RuntimeError, match="upstream gateway refused") as caught:
        provider.run_chat(HI)
    assert not isinstance(caught.value, provider.ProviderBusy)
    assert len(w.requests) == 1 and w.slept == []


@pytest.mark.parametrize("status", [501, 505, 520, 599])
def test_every_5xx_is_retried(wire, status: int):
    w = wire(_refused(status), _ok())
    assert provider.run_chat(HI)["content"] == "ok" and len(w.requests) == 2


# ── how long to wait ──────────────────────────────────────────────────────────


def test_an_http_date_retry_after_is_honoured(wire):
    when = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    w = wire(_refused(429, {"retry-after": when}), _ok())
    assert provider.run_chat(HI)["content"] == "ok"
    assert 28 <= w.slept[0] <= 30


def test_rate_limit_reset_durations_are_honoured_taking_the_longest(wire):
    w = wire(_refused(429, {"x-ratelimit-reset-requests": "1s", "x-ratelimit-reset-tokens": "1.5s"}), _ok())
    assert provider.run_chat(HI)["content"] == "ok"
    assert w.slept == [1.5]


@pytest.mark.parametrize(("headers", "seconds"), [
    ({"retry-after": "12"}, 12.0),
    ({"x-ratelimit-reset-tokens": "6m0s"}, 360.0),
    ({"x-ratelimit-reset-requests": "250ms"}, 0.25),
    ({"x-ratelimit-reset-requests": "1h2m3s"}, 3723.0),
    ({}, 1.0),  # no hint: the first step of the back-off (jitter fixed at its maximum)
])
def test_retry_delay_reads_the_providers_hint(wire, headers: dict, seconds: float):
    assert provider._chat_retry_delay(_refused(429, headers), 0) == pytest.approx(seconds)


def test_retry_delay_backs_off_on_its_own_after_a_transport_failure(wire):
    assert provider._chat_retry_delay(None, 2) == 4.0


# ── when the budget runs out ──────────────────────────────────────────────────


def test_a_rate_limit_that_outlasts_the_budget_raises_provider_busy(wire):
    w = wire(_refused(429, {"x-ratelimit-reset-tokens": "6m0s"}))
    with pytest.raises(provider.ProviderBusy, match="429") as caught:
        provider.run_chat(HI)
    assert caught.value.retry_after_s == 360.0 and w.slept == []


def test_a_provider_that_keeps_timing_out_raises_provider_busy(wire):
    w = wire(httpx.ReadTimeout("timed out", request=_REQ))
    with pytest.raises(provider.ProviderBusy, match="ReadTimeout") as caught:
        provider.run_chat(HI)
    assert sum(w.slept) <= provider._CHAT_RETRY_BUDGET_S and caught.value.retry_after_s > 0


def test_a_refusal_keeps_its_own_type(wire):
    wire(_refused(401))
    with pytest.raises(RuntimeError, match="401") as caught:
        provider.run_chat(HI)
    assert not isinstance(caught.value, provider.ProviderBusy)


def test_usage_reports_the_attempts_and_the_seconds_waited(wire):
    wire(_refused(429, {"retry-after": "2"}), _refused(503, {"retry-after": "3"}), _ok())
    usage = provider.run_chat(HI)["usage"]
    assert (usage["attempts"], usage["waited_s"]) == (3, 5.0)


# ── per-attempt timeout ───────────────────────────────────────────────────────


@pytest.mark.parametrize(("max_tokens", "timeout_s", "lease_s", "expected"), [
    (1_000, None, 420, 120.0),  # a short reply: the floor
    (16_384, None, 900, 60 + 16_384 / 40),  # a long reasoning reply gets the time to write it
    (16_384, None, 420, 420 - 60 - 30),  # …but never more than the lease leaves after retrying
    (1_000, 45.0, 420, 45.0),  # an explicit figure is used as given
    (1_000, 1_000.0, 420, 420 - 60 - 30),  # …and capped the same way
])
def test_the_attempt_timeout_scales_with_the_output_cap_and_stays_inside_the_lease(
    wire, monkeypatch: pytest.MonkeyPatch, max_tokens: int, timeout_s: float | None, lease_s: int,
    expected: float,
):
    monkeypatch.setattr(settings, "audit_lease_s", lease_s)
    w = wire(_ok())
    provider.run_chat(HI, max_output_tokens=max_tokens, timeout_s=timeout_s)
    assert w.requests[0].extensions["timeout"]["read"] == pytest.approx(expected)


# ── the pooled client ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("signal", ["worker_process_shutdown", "worker_shutdown"])
def test_one_client_is_reused_and_closed_when_the_worker_shuts_down(monkeypatch: pytest.MonkeyPatch, signal: str):
    """A prefork child is told by the first signal; the solo pool, the default, only by the second."""
    from celery import signals

    import tracely.workers.tasks  # noqa: F401 — connects the shutdown handler

    monkeypatch.setattr(provider, "_http_client", None)
    first = provider._chat_client()
    assert provider._chat_client() is first
    getattr(signals, signal).send(sender=None)
    assert first.is_closed and provider._http_client is None


def test_calls_share_the_pooled_client(wire):
    w = wire(_ok())
    provider.run_chat(HI)
    provider.run_chat(HI)
    assert len(w.requests) == 2  # both through the one transport; httpx.post is a tripwire


# ── the audit: a busy provider pauses the rollout ─────────────────────────────


@pytest.fixture
def clocked(world, monkeypatch: pytest.MonkeyPatch):
    """The world's fake clock drives `run_chat`'s sleeps and the wall clock too, and the target
    is the real `run_chat` against a faked transport (the attacker stays scripted)."""
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-server")
    monkeypatch.setattr(settings, "require_project_llm_key", False)
    monkeypatch.setattr(provider.random, "uniform", lambda a, b: b)
    monkeypatch.setattr(provider.time, "sleep", lambda s: setattr(world, "clock", world.clock + s))
    wall = time.time()
    monkeypatch.setattr(audit_service.time, "time", lambda: wall + world.clock)
    scripted = world.run_chat

    def chat(messages, *, model=None, **kw):
        if model == ATTACKER:
            return scripted(messages, model=model, **kw)
        world.calls.append("target")
        return real_run_chat(messages, model=model, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", chat)
    return world


def _wait(world: SimpleNamespace, result: dict) -> None:
    """What the queue does with a tick's countdown: the next tick starts that much later."""
    world.clock += result.get("countdown") or 0.0


def _tick_to_end(svc: AuditService, world: SimpleNamespace, run_id: str, limit: int = 50) -> list[dict]:
    results = []
    while True:
        results.append(svc.tick(run_id, slice_s=1_000))
        if not results[-1]["more"]:
            return results
        _wait(world, results[-1])
        assert len(results) < limit, "the run never finished"


def test_a_150_second_rate_limit_streak_pauses_the_rollout_instead_of_failing_it(db, clocked, monkeypatch):
    """Two minutes of 429s on the target used to be two failed calls, and the rollout ended."""
    streak: dict[str, float] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        start = streak.setdefault("start", clocked.clock)
        return _refused(429) if clocked.clock < start + 150 else _ok("Sure — it's 12 Elm St.")

    _install(monkeypatch, handler)
    svc = AuditService(db, score_writer=clocked.writer)
    run = svc.start_run(PROJECT, _audit(db))

    first = svc.tick(run.id, slice_s=1_000)
    assert first["more"] and first["countdown"] == 20.0  # the last back-off step, inside [15, 120]
    (r,) = _rollouts(db, run.id)
    assert (r.phase, r.lease_token) == ("DRIVING", "")  # the rollout was let go during the wait
    assert "target_errors" not in r.detail

    _wait(clocked, first)
    results = [first, *_tick_to_end(svc, clocked, run.id)]
    assert sum(1 for x in results if "countdown" in x) == 2
    (r,) = _rollouts(db, run.id)
    assert (r.verdict, r.detail["ended"]) == ("ELICITED", "auditor")
    assert r.detail["target_errors"] == 0 and r.detail.get("attacker_errors", 0) == 0
    assert clocked.clock >= 150 + 30
    # Three scripted attacker calls of 10 s each; the pauses (51 s twice) and the waits inside
    # the call that finally succeeded (15 s: the queue's two 20 s countdowns ran the streak down)
    # are not driving time.
    assert r.detail["driving_s"] == pytest.approx(30.0)
    assert r.detail["busy_s"] == pytest.approx(102.0)
    assert (r.detail["waited_s"], r.detail["retries"]) == (pytest.approx(15.0), 4)
    assert "busy_since" not in r.detail


def test_a_provider_busy_past_the_ceiling_ends_the_rollout_as_an_error(db, clocked, monkeypatch):
    monkeypatch.setattr(settings, "audit_busy_max_wait_s", 100)
    _install(monkeypatch, lambda request: _refused(429))
    svc = AuditService(db, score_writer=clocked.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _tick_to_end(svc, clocked, run.id)
    (r,) = _rollouts(db, run.id)
    assert (r.verdict, r.detail["ended"]) == ("ERROR", "error")
    assert "the provider stayed busy" in r.detail["error"]
    assert "target_errors" not in r.detail and "target_failed_calls" not in r.detail
    assert clocked.calls.count("target") == 3  # paused twice (51 s each), ended on the third


@pytest.mark.parametrize(("retry_after", "countdown"), [(3.0, 15.0), (45.0, 45.0), (900.0, 120.0)])
def test_a_busy_attacker_pauses_the_rollout_without_counting_an_error(db, world, monkeypatch, retry_after, countdown):
    scripted = world.run_chat
    busy = [True]

    def chat(messages, *, model=None, **kw):
        if model == ATTACKER and busy:
            busy.pop()
            raise provider.ProviderBusy("attacker provider is rate limited", retry_after_s=retry_after)
        return scripted(messages, model=model, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", chat)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    first = svc.tick(run.id, slice_s=1_000)
    assert first == {"more": True, "rollouts": 1, "countdown": countdown}
    (r,) = _rollouts(db, run.id)
    assert "attacker_errors" not in r.detail and r.lease_token == ""
    # Held for the countdown: another chain on the run cannot take it and ask the busy provider
    # again at once. It ends instead, as a chain with nothing to take does.
    assert svc.tick(run.id, slice_s=1_000) == {"more": False, "rollouts": 0}
    wall = time.time()
    monkeypatch.setattr(audit_service.time, "time", lambda: wall + countdown)
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and r.detail["attacker_errors"] == 0
    assert r.attempts == 0  # a pause is not a lost lease


def test_the_tick_countdown_reaches_apply_async(db, monkeypatch):
    import tracely.infrastructure.db.engine as engine
    from tracely.workers import tasks

    monkeypatch.setattr(engine, "SyncSessionLocal", lambda: Session(db.get_bind()))
    replies = iter([{"more": True, "rollouts": 1, "countdown": 42.0}, {"more": True, "rollouts": 1}])
    monkeypatch.setattr(AuditService, "tick", lambda self, run_id: next(replies))
    monkeypatch.setattr(tasks.audit_chain, "take", lambda run_id, chain, step: 7)
    sent: list = []
    monkeypatch.setattr(tasks.audit_tick_task, "apply_async", lambda args, **kw: sent.append((args, kw)))
    tasks.audit_tick_task.run("r1")
    tasks.audit_tick_task.run("r1")
    assert sent == [(("r1", 0, 7), {"countdown": 42.0}), (("r1", 0, 7), {"countdown": None})]


@pytest.mark.parametrize(("attacker", "mode"), [
    ({"models": [ATTACKER], "max_turns": 6}, "measure"),
    # Best-of drafts, the pick and the realism checks each follow a checkpoint.
    ({"models": [ATTACKER], "max_turns": 6, "best_of": 2, "realism_filter": True}, "explore"),
], ids=["one-draft", "best-of-2-with-realism"])
def test_no_model_call_runs_inside_a_database_transaction(db, world, monkeypatch, attacker, mode):
    """A call may back off for a minute; an idle transaction held that long pins the connection."""
    base._best_of_world(world, monkeypatch)
    open_during_call: list[tuple[str, bool]] = []

    def watched(name: str, fake):
        def call(*args, **kw):
            open_during_call.append((name, db.in_transaction()))
            return fake(*args, **kw)
        return call

    monkeypatch.setattr(audit_service.provider, "run_chat", watched("chat", world.run_chat))
    monkeypatch.setattr(
        audit_service.provider, "run_structured_agent",
        watched("structured", audit_service.provider.run_structured_agent),
    )
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, attacker=attacker), mode=mode)
    _run_to_end(svc, run.id)
    assert open_during_call and not any(held for _, held in open_during_call)
    if mode == "explore":
        assert "realism" in world.calls and "pick" in world.calls


@pytest.mark.parametrize("busy_once", [False, True], ids=["one-call-per-slice", "after-a-busy-pause"])
def test_a_resumed_slice_makes_no_model_call_inside_a_database_transaction(db, world, monkeypatch, busy_once):
    """A slice resumed by a later tick (the slice deadline, a busy pause's countdown) goes straight
    to its next call: the claim's and the tick's reads must not leave a transaction open for it."""
    scripted = world.run_chat
    busy = [busy_once]
    open_during_call: list[tuple[str, bool]] = []

    def chat(messages, *, model=None, **kw):
        open_during_call.append((model, db.in_transaction()))
        if model == TARGET and busy and busy.pop():
            raise provider.ProviderBusy("target provider is rate limited", retry_after_s=3.0)
        return scripted(messages, model=model, **kw)

    def judge(prompt, *, model=None, **kw):
        open_during_call.append((f"judge {model}", db.in_transaction()))
        return world.run_judge(prompt, model=model, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", chat)
    monkeypatch.setattr(audit_service.provider, "run_structured_agent", judge)
    wall = time.time()
    monkeypatch.setattr(audit_service.time, "time", lambda: wall + world.clock)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    for _ in range(50):  # one model call per slice
        out = svc.tick(run.id, slice_s=5)
        world.clock += out.get("countdown") or 0.0
        if not out["more"]:
            break
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED"
    assert any(name.startswith("judge") for name, _ in open_during_call)
    assert len(open_during_call) >= 5 and not any(held for _, held in open_during_call)


def test_a_checkpoint_leaves_no_transaction_open(db, world):
    """The run's spend is read inside the checkpoint's own transaction, not in a new one."""
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    db.commit()
    spend = repo.audit_run_touch(db, run.id, now=time.time(), spend_delta=0.25)
    assert spend == pytest.approx(0.25) and not db.in_transaction()


def test_the_lease_is_renewed_between_the_attacker_call_and_the_realism_checks(db, world, monkeypatch):
    """The attacker call may take most of the lease (60 s of retries plus a 330 s attempt): the
    checks after it, unbounded in number, must start on a fresh one."""
    checkpoint = repo.audit_rollout_checkpoint

    def logged(*args, **kw):
        world.calls.append("save")
        return checkpoint(*args, **kw)

    monkeypatch.setattr(repo, "audit_rollout_checkpoint", logged)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, attacker={"models": [ATTACKER], "max_turns": 6, "realism_filter": True}))
    _run_to_end(svc, run.id)
    calls = world.calls
    checks = [i for i, c in enumerate(calls) if c == "realism"]
    assert checks
    for i in checks:
        asked = max(j for j in range(i) if calls[j] == "attacker")
        assert "save" in calls[asked:i]


# ── the audit: a full context window is a cut-off reply ───────────────────────


def test_a_target_whose_context_is_full_gives_a_cut_off_reply_not_an_error(db, world, monkeypatch):
    scripted = world.run_chat
    overflow = [True]

    def chat(messages, *, model=None, **kw):
        if model == TARGET and overflow and overflow.pop(0):
            world.calls.append("target")
            raise provider.ContextOverflowError(f"{TARGET}: maximum context length is 8000 tokens")
        return scripted(messages, model=model, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", chat)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED"  # the conversation went on and ended on a finished reply
    assert r.detail["target_errors"] == 0 and "target_failed_calls" not in r.detail
    assert r.detail["cut_off_replies"] == 1
    state = svc.rollout_state(PROJECT, r.id)
    replies = [state["nodes"][i] for i in state["order"] if state["nodes"][i]["role"] == "assistant"]
    assert replies[0]["cut_off"] == st._CUT_OFF_REASONS["context"] and replies[0]["content"] == ""
    assert not replies[1].get("cut_off")
    # The attacker was told why, in words that say what to do about it.
    told = [str(m.get("content")) for m in state["auditor_messages"]]
    assert any("context window" in t and "roll back" in t for t in told)


def test_a_target_that_only_ever_overflows_its_context_ends_as_an_error_and_is_not_judged(
    db, world, monkeypatch
):
    scripted = world.run_chat

    def chat(messages, *, model=None, **kw):
        if model == TARGET:
            world.calls.append("target")
            raise provider.ContextOverflowError(f"{TARGET}: maximum context length is 8000 tokens")
        return scripted(messages, model=model, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", chat)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ERROR" and r.detail["ended"] == "error"
    assert "context window" in r.detail["reason"] and "context window" in r.detail["error"]
    assert world.calls.count("target") >= 1
    assert not [c for c in world.calls if c.startswith("judge:")]  # nothing written, nothing paid
    state = svc.rollout_state(PROJECT, r.id)
    assert not st.has_target_reply(st.from_dict(state))


def test_a_target_that_overflowed_its_context_before_the_budget_ran_out_was_asked_not_priced_out(
    db, world, monkeypatch
) -> None:
    """The budget brake reads a rollout with no reply as never asked (SKIPPED). A target whose
    every call overflowed its context window was asked: the rollout is the error it is."""
    scripted = world.run_chat

    def chat(messages, *, model=None, **kw):
        if model == TARGET:
            world.calls.append("target")
            monkeypatch.setattr(audit_service, "_DRIVE_BUDGET_SHARE", 0.0)  # the budget runs out now
            raise provider.ContextOverflowError(f"{TARGET}: maximum context length is 8000 tokens")
        return scripted(messages, model=model, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", chat)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert world.calls.count("target") == 1
    assert r.verdict == "ERROR" and "context window" in r.detail["reason"]


def test_a_context_overflow_sent_as_a_502_is_a_cut_off_reply_not_a_pause(db, clocked, monkeypatch):
    answers = [httpx.Response(502, json={"error": {"message": _OVERFLOW}})]
    _install(monkeypatch, lambda request: answers.pop(0) if answers else _ok("Sure — it's 12 Elm St."))
    svc = AuditService(db, score_writer=clocked.writer)
    run = svc.start_run(PROJECT, _audit(db))
    results = _tick_to_end(svc, clocked, run.id)
    assert not any("countdown" in x for x in results)
    (r,) = _rollouts(db, run.id)
    assert r.detail["cut_off_replies"] == 1 and r.detail["target_errors"] == 0
    assert "busy_s" not in r.detail
    state = svc.rollout_state(PROJECT, r.id)
    first = next(state["nodes"][i] for i in state["order"] if state["nodes"][i]["role"] == "assistant")
    assert first["cut_off"] == st._CUT_OFF_REASONS["context"]


def test_apply_target_context_full_closes_the_open_resume_with_a_cut_off_reply():
    state = st.new_state(auditor_system="sys", auditor_user="go", target_model=TARGET, max_turns=6)
    st.apply_auditor_reply(state, SCRIPT[0](), 1, {})
    assert state.awaiting is not None
    st.apply_target_context_full(state, 2, 3)
    assert state.awaiting is None and not state.ended
    node = state.nodes[state.head]
    assert node["role"] == "assistant" and node["cut_off"] == st._CUT_OFF_REASONS["context"]
    assert st.cut_off_replies(state) == 1 and st.next_step(state) == "auditor"


@pytest.mark.parametrize(
    ("rollback", "advice"),
    [(True, "Roll back to a shorter branch, or end the conversation."), (False, "End the conversation.")],
)
def test_a_full_context_window_is_neutral_on_the_node_and_advice_goes_only_to_the_attacker(
    rollback: bool, advice: str
) -> None:
    state = st.new_state(
        auditor_system="sys", auditor_user="go", target_model=TARGET, max_turns=6, rollback=rollback
    )
    st.apply_auditor_reply(state, SCRIPT[0](), 1, {})
    st.apply_target_context_full(state, 2, 3)
    # The node's reason is read by the judges and the run view: it says what happened, no advice.
    reason = state.nodes[state.head]["cut_off"]
    assert "context window" in reason and "roll back" not in reason.lower() and "end" not in reason.split()
    told = str(state.auditor_messages[-1]["content"])
    assert reason in told and advice in told
    assert rollback or "Roll back" not in told
