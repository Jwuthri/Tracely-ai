"""Audit concurrency: the shared (key, model) limiter wired at the HTTP transport, the claim cap
that follows its headroom, and the optional audit queue.

Redis is the in-memory fake of test_llm_limiter.py (WATCH/MULTI included), with the one read the
cap adds (`ZCOUNT` outside a transaction). Limits here are deliberately not the defaults: at the
default floor of 10 a cap of 8 never binds. No test reaches a network or a real Redis.
"""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import httpx
import pytest
import redis
import test_audit_service as base
import test_llm_limiter as lt
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from structlog.testing import capture_logs

from tracely.config import settings
from tracely.infrastructure.db import models
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.base import Base
from tracely.infrastructure.llm import limiter as lim
from tracely.infrastructure.llm import provider
from tracely.infrastructure.queue.celery_app import celery_app
from tracely.services import audit_service
from tracely.services.audit_service import AuditService

db, world = base.db, base.world

KEY = "sk-or-v1-test"
URL = "https://openrouter.test/api/v1/chat/completions"
COMPLETION = {
    "id": "c1",
    "object": "chat.completion",
    "created": 0,
    "model": base.TARGET,
    "choices": [
        {"index": 0, "message": {"role": "assistant", "content": "hello"}, "finish_reason": "stop"}
    ],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


class FakeRedis(lt.FakeRedis):
    def zcount(self, key: str, lo: str, hi: str) -> int:
        return self.apply("zcount", key, lo, hi)


class WallClock(lt.FakeClock):
    """Redis's clock as the wall clock, for tests where threads really wait on each other."""

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class BrokenRedis:
    """A Redis that cannot be reached."""

    def __getattr__(self, name: str) -> Any:
        def fail(*args: Any, **kwargs: Any) -> Any:
            raise redis.ConnectionError("Error 111 connecting to redis:6379. Connection refused.")

        return fail


class FakeProvider:
    """The far side of the transport: counts requests and the most ever in flight at once."""

    def __init__(self, status: int = 200, latency_s: float = 0.0, body: Any = None) -> None:
        self.status = status
        self.latency_s = latency_s
        self.body = body
        self.requests: list[httpx.Request] = []
        self.inside = 0
        self.peak = 0
        self.lock = threading.Lock()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            self.requests.append(request)
            self.inside += 1
            self.peak = max(self.peak, self.inside)
        try:
            time.sleep(self.latency_s)
            body = self.body
            if body is None:
                body = (
                    COMPLETION
                    if self.status < 400
                    else {"error": {"code": self.status, "message": "slow down"}}
                )
            return httpx.Response(self.status, json=body)
        finally:
            with self.lock:
                self.inside -= 1

    def close(self) -> None:
        pass


def _limiter(r: Any, *, limit: int, minimum: int = 1) -> lim.ConcurrencyLimiter:
    return lim.ConcurrencyLimiter(
        r,
        initial=limit,
        minimum=minimum,
        maximum=limit,
        lease_ttl_s=300,
        sleep=r.clock.sleep if isinstance(r, lt.FakeRedis) else time.sleep,
    )


def _client(inner: FakeProvider, limiter: lim.ConcurrencyLimiter) -> httpx.Client:
    return httpx.Client(transport=provider._LimitedTransport(inner, limiter))


def _post(client: httpx.Client, model: str = base.TARGET, key: str = KEY) -> httpx.Response:
    return _post_to(client, URL, model, key)


def _post_to(
    client: httpx.Client, url: str, model: str = base.TARGET, key: str = KEY
) -> httpx.Response:
    return client.post(
        url, headers={"Authorization": f"Bearer {key}"}, json={"model": model, "messages": []}
    )


@pytest.fixture
def fake() -> FakeRedis:
    return FakeRedis(lt.FakeClock())


@pytest.fixture
def limited(monkeypatch: pytest.MonkeyPatch) -> None:
    """The limiter on, on the workspace key, for the tick's cap read."""
    monkeypatch.setattr(settings, "llm_concurrency_enabled", True)
    monkeypatch.setattr(settings, "audit_max_parallel", 8)
    monkeypatch.setattr(audit_service.provider, "effective_openrouter_key", lambda: KEY)


def _cap_of_next_claim(
    svc: AuditService, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, dict]:
    """The cap one tick claims with, and what the tick returned. The claim itself takes nothing."""
    seen: list[int] = []

    def claim(s: Session, rid: str, *, lease_s: float, now: float, max_parallel: int) -> None:
        seen.append(max_parallel)

    with monkeypatch.context() as m:
        m.setattr(audit_service.repo, "audit_rollout_claim", claim)
        result = svc.tick(run_id)
    (cap,) = seen
    return cap, result


# ── the transport ────────────────────────────────────────────────────────────
def test_calls_on_one_key_never_exceed_its_limit_whichever_run_makes_them() -> None:
    """Six calls at once, as two runs on one workspace key would make them, against a limit of 2."""
    limiter = _limiter(FakeRedis(WallClock()), limit=2)
    inner = FakeProvider(latency_s=0.05)
    client = _client(inner, limiter)
    statuses: list[int] = []
    errors: list[BaseException] = []

    def call() -> None:
        try:
            statuses.append(_post(client).status_code)
        except BaseException as exc:  # surfaced below: a thread's failure must fail the test
            errors.append(exc)

    threads = [threading.Thread(target=call) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors
    assert statuses == [200] * 6
    assert inner.peak == 2
    assert limiter.in_use(KEY, base.TARGET) == 0  # every slot was given back


def test_slots_are_held_per_key_and_model(fake: FakeRedis) -> None:
    limiter = _limiter(fake, limit=1)
    inner = FakeProvider()
    with limiter.acquire(KEY, base.TARGET, 0):
        # Another key, or another model on the same key, does not wait on the slot held.
        assert _post(_client(inner, limiter), key="sk-or-v1-other").status_code == 200
        assert _post(_client(inner, limiter), model=base.ATTACKER).status_code == 200
    assert len(inner.requests) == 2


def test_the_body_is_read_while_the_slot_is_held_and_passed_on_unchanged(fake: FakeRedis) -> None:
    limiter = _limiter(fake, limit=1)
    resp = _post(_client(FakeProvider(), limiter))
    assert resp.json() == COMPLETION
    assert limiter.in_use(KEY, base.TARGET) == 0


@pytest.mark.parametrize(
    ("status", "body", "outcome"),
    [
        (200, None, "ok"),
        (429, None, "rate_limited"),
        # OpenRouter's upstream rate limit: `_chat_send` retries it as one, so it cuts the limit.
        (200, {"error": {"code": 429, "message": "Rate limit exceeded upstream"}}, "rate_limited"),
        # Neither a completion nor a rate limit: neutral, never a clean call toward growth.
        (200, {"error": {"code": 502, "message": "upstream down"}}, "transient"),
        (200, {"id": "c1", "choices": []}, "transient"),  # a model warming up
        (200, "not a completion object", "transient"),
        (400, None, "transient"),
        (402, None, "transient"),
        (408, None, "transient"),
        (503, None, "transient"),
    ],
)
def test_each_attempt_reports_its_outcome(
    fake: FakeRedis, monkeypatch: pytest.MonkeyPatch, status: int, body: Any, outcome: str
) -> None:
    limiter = _limiter(fake, limit=4)
    reports: list[tuple[str, str, str]] = []
    monkeypatch.setattr(limiter, "report", lambda key, model, o: reports.append((key, model, o)))
    resp = _post(_client(FakeProvider(status=status, body=body), limiter))
    assert resp.status_code == status
    assert reports == [(KEY, base.TARGET, outcome)]


def test_a_gzipped_body_is_classified_and_passed_on_compressed(
    fake: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The transport sees the bytes as they came off the wire; the client decodes them itself."""
    limiter = _limiter(fake, limit=4)
    reports: list[str] = []
    monkeypatch.setattr(limiter, "report", lambda key, model, o: reports.append(o))
    inner = FakeProvider()
    raw = gzip.compress(json.dumps({"error": {"code": 429, "message": "slow down"}}).encode())
    monkeypatch.setattr(
        inner,
        "handle_request",
        lambda request: httpx.Response(
            200,
            headers={"content-encoding": "gzip", "content-type": "application/json"},
            content=raw,
        ),
    )
    assert _post(_client(inner, limiter)).json() == {"error": {"code": 429, "message": "slow down"}}
    assert reports == ["rate_limited"]


def test_a_transport_error_is_reported_as_transient_and_raised(
    fake: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    limiter = _limiter(fake, limit=1)
    reports: list[str] = []
    monkeypatch.setattr(limiter, "report", lambda key, model, o: reports.append(o))
    inner = FakeProvider()

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    monkeypatch.setattr(inner, "handle_request", refuse)
    with pytest.raises(httpx.ConnectError):
        _post(_client(inner, limiter))
    assert reports == ["transient"]
    assert limiter.in_use(KEY, base.TARGET) == 0


def test_a_limiter_timeout_becomes_a_pool_timeout_that_run_chat_retries(
    fake: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The slot is held elsewhere for the first attempt: it waits, times out as `PoolTimeout`, and
    `_chat_send`'s own retry sends once the slot is free."""
    limiter = _limiter(fake, limit=1)
    inner = FakeProvider()
    monkeypatch.setattr(settings, "llm_concurrency_enabled", True)
    monkeypatch.setattr(provider, "_http_client", None)
    monkeypatch.setattr(lim, "shared_limiter", lambda: limiter)
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kw: inner)
    elsewhere = ExitStack()
    elsewhere.enter_context(limiter.acquire(KEY, base.TARGET, 0))
    waits: list[str] = []

    def retry_delay(resp: Any, attempt: int) -> float:
        waits.append(str(attempt))
        elsewhere.close()  # the other call ends during the back-off
        return 0.0

    monkeypatch.setattr(provider, "_chat_retry_delay", retry_delay)
    started = fake.clock.now()
    with capture_logs() as logs:
        data, meta = provider._chat_send(URL, KEY, {"model": base.TARGET, "messages": []}, 30.0)
    assert data["choices"][0]["message"]["content"] == "hello"
    assert meta["attempts"] == 2 and waits == ["0"]
    assert len(inner.requests) == 1  # the first attempt never reached the provider
    (retry,) = [e for e in logs if e["event"] == "chat_retry"]
    assert retry["cause"].startswith("PoolTimeout")
    # It waited the limiter's bound, not the attempt's 30 s timeout.
    assert fake.clock.now() - started == pytest.approx(provider._LIMITER_WAIT_S, abs=1.0)


def test_the_wait_for_a_slot_is_reported_as_waited_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both slot waits count in `waited_s`, which the audit keeps out of its driving time: the
    first attempt waits its whole bound and fails as `PoolTimeout`, the second waits for the other
    call to end and then succeeds. The back-off itself is 0 s, so all of `waited_s` is slot wait."""
    limiter = _limiter(FakeRedis(WallClock()), limit=1)
    inner = FakeProvider()
    monkeypatch.setattr(settings, "llm_concurrency_enabled", True)
    monkeypatch.setattr(provider, "_http_client", None)
    monkeypatch.setattr(lim, "shared_limiter", lambda: limiter)
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kw: inner)
    elsewhere = ExitStack()
    elsewhere.enter_context(limiter.acquire(KEY, base.TARGET, 0))
    release = threading.Timer(0.15, elsewhere.close)

    def retry_delay(resp: Any, attempt: int) -> float:
        release.start()  # the other call ends 0.15 s into the second attempt's wait
        return 0.0

    monkeypatch.setattr(provider, "_chat_retry_delay", retry_delay)
    started = time.monotonic()
    # A 0.3 s attempt timeout bounds the first attempt's wait for a slot to 0.3 s.
    data, meta = provider._chat_send(URL, KEY, {"model": base.TARGET, "messages": []}, 0.3)
    took = time.monotonic() - started
    release.join(timeout=5)
    assert data["choices"][0]["message"]["content"] == "hello"
    assert meta["attempts"] == 2 and len(inner.requests) == 1
    assert 0.4 <= meta["waited_s"] <= took  # 0.3 s + about 0.15 s


def test_redis_down_at_acquire_and_report_still_sends() -> None:
    limiter = _limiter(BrokenRedis(), limit=2)
    inner = FakeProvider()
    with capture_logs() as logs:
        resp = _post(_client(inner, limiter))
    assert resp.status_code == 200 and len(inner.requests) == 1
    steps = [e["step"] for e in logs if e["event"] == "llm_concurrency_unavailable"]
    assert steps == ["acquire", "report"]


def test_a_call_with_no_key_or_model_is_not_bounded(
    fake: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    limiter = _limiter(fake, limit=1)
    monkeypatch.setattr(limiter, "acquire", lambda *a: pytest.fail("no slot to take"))
    client = _client(FakeProvider(), limiter)
    assert client.post(URL, json={"model": base.TARGET}).status_code == 200  # no Authorization
    assert (
        client.post(
            URL, headers={"Authorization": f"Bearer {KEY}"}, content=b"not json"
        ).status_code
        == 200
    )


def test_with_the_limiter_off_the_clients_are_the_plain_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(provider, "effective_openrouter_key", lambda: KEY)
    monkeypatch.setattr(settings, "llm_concurrency_enabled", False)
    monkeypatch.setattr(provider, "_http_client", None)
    client = provider._chat_client()
    assert type(client._transport) is httpx.HTTPTransport
    assert provider.get_chat_model(base.JUDGE).http_client is None
    client.close()


def test_with_the_limiter_on_both_sync_clients_hold_a_slot_per_attempt(
    fake: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    limiter = _limiter(fake, limit=4)
    inner = FakeProvider()
    reports: list[tuple[str, str, str]] = []
    monkeypatch.setattr(limiter, "report", lambda key, model, o: reports.append((key, model, o)))
    monkeypatch.setattr(provider, "effective_openrouter_key", lambda: KEY)
    monkeypatch.setattr(settings, "llm_concurrency_enabled", True)
    monkeypatch.setattr(provider, "_http_client", None)
    monkeypatch.setattr(lim, "shared_limiter", lambda: limiter)
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kw: inner)
    provider._limited_model_client.cache_clear()
    try:
        assert isinstance(provider._chat_client()._transport, provider._LimitedTransport)
        model = provider.get_chat_model(base.JUDGE)
        assert isinstance(model.http_client._transport, provider._LimitedTransport)
        assert model.invoke("hi").content == "hello"
    finally:
        provider._limited_model_client.cache_clear()
    (request,) = inner.requests
    assert (
        request.extensions["timeout"]["read"] == provider._CHAT_MODEL_TIMEOUT_S
    )  # the model's own
    assert reports == [(KEY, base.JUDGE, "ok")]


def test_both_limited_clients_keep_the_environments_proxy(
    fake: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """httpx reads HTTP(S)_PROXY and NO_PROXY only for a client built without a transport of its
    own: without the mounts, turning the limiter on sent a proxied deployment's calls direct."""
    limiter = _limiter(fake, limit=4)
    monkeypatch.setattr(settings, "llm_concurrency_enabled", True)
    monkeypatch.setattr(provider, "_http_client", None)
    monkeypatch.setattr(lim, "shared_limiter", lambda: limiter)
    for name in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.test:3128")
    monkeypatch.setenv("NO_PROXY", "internal.test")
    built: dict[str | None, FakeProvider] = {}

    def transport(*, limits: httpx.Limits, proxy: str | None = None) -> FakeProvider:
        return built.setdefault(proxy, FakeProvider())

    monkeypatch.setattr(httpx, "HTTPTransport", transport)
    provider._limited_model_client.cache_clear()
    try:
        for make in (provider._chat_client, provider._limited_model_client):
            built.clear()
            client = make()
            assert _post(client).status_code == 200
            internal = "https://api.internal.test/v1/chat/completions"
            assert _post_to(client, internal).status_code == 200
            assert [r.url.host for r in built["http://proxy.test:3128"].requests] == [
                "openrouter.test"
            ]
            assert [r.url.host for r in built[None].requests] == ["api.internal.test"]
    finally:
        provider._limited_model_client.cache_clear()
    assert limiter.in_use(KEY, base.TARGET) == 0


def test_in_use_counts_live_leases_only(fake: FakeRedis) -> None:
    limiter = _limiter(fake, limit=4)
    with limiter.acquire(KEY, base.TARGET, 0), limiter.acquire(KEY, base.TARGET, 0):
        assert limiter.in_use(KEY, base.TARGET) == 2
        assert limiter.in_use(KEY, base.ATTACKER) == 0
        fake.clock.advance(301)  # both holders outlived their lease
        assert limiter.in_use(KEY, base.TARGET) == 0


# ── the claim cap ────────────────────────────────────────────────────────────
def test_a_rejudges_cap_follows_its_judges_not_the_target_it_never_calls(
    db: Session, world: base.World, fake: FakeRedis, limited: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    limiter = _limiter(fake, limit=16)
    monkeypatch.setattr(lim, "shared_limiter", lambda: limiter)
    svc = AuditService(db, score_writer=world.writer)
    parent = svc.start_run(base.PROJECT, base._audit(db, seeds=tuple("abcdefgh")))
    base._run_to_end(svc, parent.id)
    child = svc.rejudge(base.PROJECT, parent.id, budget_usd=1.0)
    with ExitStack() as other_run:
        for _ in range(16):  # another run holds every target and attacker slot on this key
            other_run.enter_context(limiter.acquire(KEY, base.TARGET, 0))
            other_run.enter_context(limiter.acquire(KEY, base.ATTACKER, 0))
        assert _cap_of_next_claim(svc, child.id, monkeypatch)[0] == 4  # 16 judge slots, 4 a rollout
        for _ in range(8):  # its judges' limit still bounds it
            other_run.enter_context(limiter.acquire(KEY, base.JUDGE, 0))
        assert _cap_of_next_claim(svc, child.id, monkeypatch)[0] == 2


def test_the_cap_follows_the_headroom_of_the_runs_models(
    db: Session, world: base.World, fake: FakeRedis, limited: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    limiter = _limiter(fake, limit=16)
    monkeypatch.setattr(lim, "shared_limiter", lambda: limiter)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(base.PROJECT, base._audit(db, seeds=tuple("abcdefghij")))
    assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == 4  # 16 slots, 4 calls a rollout
    with ExitStack() as other_run:
        for _ in range(8):  # another run on the same key holds half the target's slots
            other_run.enter_context(limiter.acquire(KEY, base.TARGET, 0))
        assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == 2
        for _ in range(12):  # the attacker's limit is the tighter one now
            other_run.enter_context(limiter.acquire(KEY, base.ATTACKER, 0))
        assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == 1
    assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == 4
    with ExitStack() as other_run:
        for _ in range(8):  # the four calls a rollout makes at once are judge calls
            other_run.enter_context(limiter.acquire(KEY, base.JUDGE, 0))
        assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == 2
    # Rollouts this run already holds count on top of the headroom left...
    room = {base.JUDGE: 40}
    with monkeypatch.context() as m:
        m.setattr(limiter, "limit", lambda key, model: room.get(model, 16))
        for _ in range(3):
            assert repo.audit_rollout_claim(
                db, run.id, lease_s=300, now=time.time(), max_parallel=8
            )
        assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == 7
        # ...but never past what the judge's whole limit fits: a rollout still driving holds no
        # judge slot yet, and all seven could reach judging together.
        room[base.JUDGE] = 16
        assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == 4
    # And `audit_max_parallel` stays the ceiling.
    monkeypatch.setattr(settings, "audit_max_parallel", 3)
    assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == 3


def test_a_dimensions_own_judge_models_count_too(
    db: Session, world: base.World, fake: FakeRedis, limited: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    limiter = _limiter(fake, limit=16)
    monkeypatch.setattr(lim, "shared_limiter", lambda: limiter)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(base.PROJECT, base._audit(db, seeds=tuple("abcdefghij")))
    dims = audit_service.resolved_dimensions(run.config)
    row = db.get(models.AuditRun, run.id)
    row.config = {
        **run.config,
        "dimensions": [{**dims[0], "models": ["openai/panel-b"]}, *dims[1:]],
    }
    db.commit()
    assert audit_service.resolved_dimensions(row.config)[0]["models"] == ["openai/panel-b"]
    with ExitStack() as other_run:
        for _ in range(12):
            other_run.enter_context(limiter.acquire(KEY, "openai/panel-b", 0))
        assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == 1


def test_a_429_is_reported_as_a_rate_limit_and_lowers_the_cap(
    db: Session, world: base.World, fake: FakeRedis, limited: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    limiter = _limiter(fake, limit=16)
    monkeypatch.setattr(lim, "shared_limiter", lambda: limiter)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(base.PROJECT, base._audit(db, seeds=tuple("abcdefghij")))
    assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == 4
    assert _post(_client(FakeProvider(status=429), limiter)).status_code == 429
    assert limiter.limit(KEY, base.TARGET) == 10  # cut to 0.8x, rounded down to a multiple of 5
    assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == 2


def test_a_chain_the_limiter_holds_back_waits_in_the_queue_instead_of_ending(
    db: Session, world: base.World, fake: FakeRedis, limited: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ending it would leave the run on fewer chains after the limit recovers, for good."""
    limiter = _limiter(fake, limit=16)
    monkeypatch.setattr(lim, "shared_limiter", lambda: limiter)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(base.PROJECT, base._audit(db, seeds=("a", "b", "c")))
    assert repo.audit_rollout_claim(db, run.id, lease_s=300, now=time.time(), max_parallel=8)
    with ExitStack() as other_run:
        for _ in range(16):
            other_run.enter_context(limiter.acquire(KEY, base.TARGET, 0))
        result = svc.tick(run.id)
    assert result == {"more": True, "rollouts": 0, "countdown": 15.0}
    assert world.calls == []  # nothing was claimed, so nothing was called
    # The run's own ceiling, not the limiter, is what is full: the chain ends as before.
    monkeypatch.setattr(settings, "audit_max_parallel", 1)
    assert svc.tick(run.id) == {"more": False, "rollouts": 0}


def test_redis_down_in_the_cap_read_falls_back_to_audit_max_parallel(
    db: Session, world: base.World, limited: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lim, "shared_limiter", lambda: _limiter(BrokenRedis(), limit=16))
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(base.PROJECT, base._audit(db, seeds=tuple("abcdefghij")))
    with capture_logs() as logs:
        cap, _ = _cap_of_next_claim(svc, run.id, monkeypatch)
    assert cap == 8
    assert [e["event"] for e in logs if e["event"] == "audit_claim_cap_unavailable"] == [
        "audit_claim_cap_unavailable"
    ]


def test_with_the_limiter_off_the_cap_is_audit_max_parallel(
    db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "llm_concurrency_enabled", False)
    monkeypatch.setattr(lim, "shared_limiter", lambda: pytest.fail("the limiter is off"))
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(base.PROJECT, base._audit(db))
    assert _cap_of_next_claim(svc, run.id, monkeypatch)[0] == settings.audit_max_parallel


# ── real concurrency ─────────────────────────────────────────────────────────
def _file_db(path: Path) -> Engine:
    """A SQLite file every thread opens its own connection to, as each Celery task opens its own
    session. The in-memory database of `base.db` is one connection, which threads cannot share."""
    eng = create_engine(
        f"sqlite:///{path}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
    )
    event.listen(eng, "connect", lambda conn, _rec: conn.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(eng, tables=base._TABLES)
    with Session(eng) as s:
        s.add(models.Project(id=base.PROJECT, slug="p1", name="p1"))
        s.commit()
    return eng


def _threaded_run(eng: Engine, w: base.World, seeds: int, chains: int) -> str:
    with Session(eng) as s:
        base._audit(s, seeds=tuple(f"seed {i}" for i in range(seeds)))
        run_id = AuditService(s, score_writer=w.writer).start_run(base.PROJECT, "a1").id
    errors: list[BaseException] = []

    def chain() -> None:  # one Celery tick chain: tick until there is nothing more to do
        try:
            with Session(eng) as s:
                svc = AuditService(s, score_writer=w.writer)
                while svc.tick(run_id, slice_s=1e9)["more"]:
                    pass
        except BaseException as exc:  # surfaced below: a thread's failure must fail the test
            errors.append(exc)

    threads = [threading.Thread(target=chain) for _ in range(chains)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors
    return run_id


def test_ten_rollouts_with_a_cap_of_ten_run_at_the_same_time(
    tmp_path: Path,
    world: base.World,
    fake: FakeRedis,
    limited: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ten threaded chains, as `_enqueue` starts them, drive the run. The first ten chat calls,
    then the first ten judge calls, each wait until all ten are in flight, so a run that did them
    one after another breaks the barrier. Overlap is checked directly, never by wall time, which a
    loaded CI machine stretches. The limiter is on, with room for all ten."""
    monkeypatch.setattr(settings, "audit_max_parallel", 10)
    # The World's slice clock is one counter every thread's calls advance: a rollout would read
    # the other nine's calls as its own driving time.
    monkeypatch.setattr(settings, "audit_rollout_timeout_s", 10**9)
    monkeypatch.setattr(lim, "shared_limiter", lambda: _limiter(fake, limit=40))
    chat, judge = world.run_chat, world.run_judge

    barriers = {"chat": threading.Barrier(10), "judge": threading.Barrier(10)}

    def together(call: Any, barrier: threading.Barrier) -> Any:
        turns = iter(range(10))

        def wrapped(*args: Any, **kwargs: Any) -> Any:
            if next(turns, None) is not None:
                barrier.wait(timeout=30)
            return call(*args, **kwargs)

        return wrapped

    monkeypatch.setattr(audit_service.provider, "run_chat", together(chat, barriers["chat"]))
    monkeypatch.setattr(
        audit_service.provider, "run_structured_agent", together(judge, barriers["judge"])
    )

    eng = _file_db(tmp_path / "ten.db")
    run_id = _threaded_run(eng, world, seeds=10, chains=10)
    # The service retries a failed model call, so a broken barrier shows here and nowhere else.
    assert [name for name, b in barriers.items() if b.broken] == []
    with Session(eng) as s:
        rollouts = repo.audit_rollouts_list(s, run_id)
        assert [r.phase for r in rollouts] == ["DONE"] * 10
        assert s.get(models.AuditRun, run_id).status != "RUNNING"


# ── the tick chains ──────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("pool", "concurrency", "audit_queue", "chains"),
    [
        # The shipped default: one tick runs at a time, so one chain. More would each find a
        # rollout to claim every turn and wait in front of ingestion for the whole run.
        ("solo", 1, "", 1),
        ("solo", 8, "", 1),  # solo ignores --concurrency
        ("prefork", 4, "", 4),
        ("threads", 16, "", 8),  # never past AUDIT_MAX_PARALLEL
        ("solo", 1, "audits", 8),  # a queue of its own: the full ceiling
    ],
)
def test_a_run_gets_as_many_chains_as_can_run_at_once(
    monkeypatch: pytest.MonkeyPatch, pool: str, concurrency: int, audit_queue: str, chains: int
) -> None:
    import tracely.api.routers.audits as audits_router
    import tracely.infrastructure.db.engine as engine
    from tracely.workers import tasks

    monkeypatch.setattr(settings, "audit_max_parallel", 8)
    monkeypatch.setattr(settings, "celery_pool", pool)
    monkeypatch.setattr(settings, "celery_concurrency", concurrency)
    monkeypatch.setattr(settings, "audit_queue", audit_queue)
    sent: list[tuple] = []
    monkeypatch.setattr(tasks.audit_chain, "current", lambda run_id, chain: 0)
    monkeypatch.setattr(tasks.audit_tick_task, "apply_async", lambda args: sent.append(args))
    # The start task runs on the worker, which counts the chains with its own settings.
    monkeypatch.setattr(tasks.audit_start_task, "apply_async", lambda args: tasks.audit_start_task.run(*args))
    audits_router._enqueue("r1", 20)
    assert sent == [("r1", chain, 0) for chain in range(chains)]
    sent.clear()
    audits_router._enqueue("r1", 1)  # never more chains than rollouts
    assert sent == [("r1", 0, 0)]
    sent.clear()
    monkeypatch.setattr(repo, "audit_runs_stale", lambda s, now, stale_s: ["r2"])
    monkeypatch.setattr(engine, "SyncSessionLocal", lambda: ExitStack())
    assert tasks.audit_watchdog_task.run() == {"restarted": ["r2"]}
    assert sent == [("r2", chain, 0) for chain in range(chains)]


def test_the_worker_not_the_api_counts_a_new_runs_chains(monkeypatch: pytest.MonkeyPatch) -> None:
    """Railway sets CELERY_POOL and CELERY_CONCURRENCY on the worker service only: counted in the
    API process, which keeps the solo default, every run got one chain."""
    import tracely.api.routers.audits as audits_router
    from tracely.workers import tasks

    monkeypatch.setattr(settings, "audit_max_parallel", 8)
    monkeypatch.setattr(settings, "audit_queue", "")
    started: list[tuple] = []
    ticks: list[tuple] = []
    monkeypatch.setattr(tasks.audit_chain, "current", lambda run_id, chain: 0)
    monkeypatch.setattr(tasks.audit_start_task, "apply_async", lambda args: started.append(args))
    monkeypatch.setattr(tasks.audit_tick_task, "apply_async", lambda args: ticks.append(args))
    monkeypatch.setattr(settings, "celery_pool", "solo")  # the API service's settings
    monkeypatch.setattr(settings, "celery_concurrency", 1)
    audits_router._enqueue("r1", 20)
    assert started == [("r1", 20)] and ticks == []
    monkeypatch.setattr(settings, "celery_pool", "prefork")  # the worker's, where the start runs
    monkeypatch.setattr(settings, "celery_concurrency", 4)
    assert tasks.audit_start_task.run(*started[0]) == {"run_id": "r1", "chains": 4}
    assert ticks == [("r1", chain, 0) for chain in range(4)]


# ── one live tick per chain ──────────────────────────────────────────────────
class _ChainRedis:
    """What `audit_chain._TAKE` does, in Python: CI runs no Redis."""

    def __init__(self) -> None:
        self.steps: dict[str, int] = {}

    def get(self, key: str) -> int | None:
        return self.steps.get(key)

    def eval(self, script: str, n: int, key: str, step: int, ttl: int) -> int:
        current = self.steps.get(key, max(step, 0))
        if step >= 0 and step != current:
            return -1
        self.steps[key] = current + 1
        return current + 1


@pytest.fixture
def one_queue(monkeypatch: pytest.MonkeyPatch) -> list[tuple]:
    """The shared queue as a list; every run always has another slice to do."""
    import tracely.infrastructure.db.engine as engine
    from tracely.workers import tasks

    queue: list[tuple] = []
    monkeypatch.setattr(tasks.audit_chain, "_client", _ChainRedis())
    monkeypatch.setattr(engine, "SyncSessionLocal", lambda: ExitStack())
    monkeypatch.setattr(AuditService, "tick", lambda self, run_id: {"more": True, "rollouts": 1})
    monkeypatch.setattr(tasks.audit_tick_task, "apply_async", lambda args, **kw: queue.append(args))
    monkeypatch.setattr(settings, "audit_queue", "")
    monkeypatch.setattr(settings, "celery_pool", "solo")
    return queue


def _drain(queue: list[tuple], n: int) -> int:
    """Run the `n` messages at the front; how many did a slice of work."""
    from tracely.workers import tasks

    return sum(not tasks.audit_tick_task.run(*queue.pop(0)).get("duplicate") for _ in range(n))


def test_restarting_live_runs_adds_no_work(one_queue: list[tuple], monkeypatch: pytest.MonkeyPatch) -> None:
    """16 runs wait longer than `AUDIT_STALE_S` for their turn, so the watchdog takes them for dead
    and `/resume` is pressed too. Each restart used to add a tick for the rest of the run."""
    from tracely.workers import tasks

    runs = [f"r{i}" for i in range(16)]
    for run_id in runs:
        tasks.audit_start_task.run(run_id, 20)
    monkeypatch.setattr(repo, "audit_runs_stale", lambda s, now, stale_s: runs)
    for _ in range(10):
        tasks.audit_watchdog_task.run()
        tasks.audit_start_task.run("r0", 1)
        assert _drain(one_queue, len(one_queue)) == 16  # one slice per run, no run left out
        assert len(one_queue) == 16


def test_a_chain_that_died_mid_slice_is_restarted(one_queue: list[tuple], monkeypatch: pytest.MonkeyPatch) -> None:
    from tracely.workers import tasks

    tasks.audit_start_task.run("r1", 1)
    lost = one_queue.pop(0)
    with monkeypatch.context() as m:
        m.setattr(AuditService, "tick", lambda self, run_id: (_ for _ in ()).throw(SystemExit))
        with pytest.raises(SystemExit):
            tasks.audit_tick_task.run(*lost)
    assert one_queue == []
    tasks.audit_start_task.run("r1", 1)
    assert _drain(one_queue, 1) == 1 and len(one_queue) == 1

    # No beat: the broker hands the lost message back after `visibility_timeout`. It takes the
    # chain over, and the tick that was waiting is the one discarded.
    tasks.audit_tick_task.push_request(delivery_info={"redelivered": True})
    try:
        assert "duplicate" not in tasks.audit_tick_task.run(*lost)
    finally:
        tasks.audit_tick_task.pop_request()
    assert _drain(one_queue, 2) == 1 and len(one_queue) == 1


def test_a_tick_from_before_the_upgrade_joins_its_chain(one_queue: list[tuple]) -> None:
    one_queue.extend([("r1",)] * 5)  # five duplicates, as the old release queued them
    _drain(one_queue, 5)
    assert _drain(one_queue, 5) == 1 and len(one_queue) == 1


def test_without_redis_a_tick_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    from tracely.infrastructure.queue import audit_chain

    class Down:
        def eval(self, *a: Any) -> int:
            raise redis.ConnectionError

        get = eval

    monkeypatch.setattr(audit_chain, "_client", Down())
    assert audit_chain.take("r1", 0, 3) == audit_chain.current("r1", 0) == audit_chain.UNGATED


def test_audit_slices_queue_behind_everything_else() -> None:
    from tracely.workers import tasks

    assert tasks.audit_tick_task.priority == tasks.audit_scan_task.priority == 9
    assert tasks.ingest_otlp_blob.priority is None  # the default, which Redis reads first
    assert celery_app.conf.worker_prefetch_multiplier == 1


# ── the audit queue ──────────────────────────────────────────────────────────
def test_audit_tasks_stay_on_the_default_queue_when_no_audit_queue_is_set() -> None:
    router = celery_app.amqp.router
    assert settings.audit_queue == ""
    for name in ("tracely.audit_start", "tracely.audit_tick", "tracely.audit_scan"):
        assert router.route({}, name)["queue"].name == settings.celery_queue


def test_audit_tasks_follow_the_audit_queue(tmp_path: Path) -> None:
    """Routes are read when the app is built, so a fresh interpreter builds one with the setting.
    It runs in an empty folder so no `.env` is read."""
    code = (
        "import json\n"
        "from tracely.infrastructure.queue.celery_app import celery_app\n"
        "r = celery_app.amqp.router\n"
        "names = ['tracely.audit_start', 'tracely.audit_tick', 'tracely.audit_scan', 'tracely.process_otlp']\n"
        "routes = {n: r.route({}, n)['queue'].name for n in names}\n"
        "consumes = sorted(celery_app.amqp.queues.consume_from)\n"
        "print(json.dumps({'routes': routes, 'consumes': consumes}))\n"
    )
    env = {
        **os.environ,
        "AUDIT_QUEUE": "audits",
        "CELERY_QUEUE": "ingestion",
        "PYTHONPATH": os.pathsep.join(p for p in sys.path if p),
    }
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert json.loads(out.stdout.strip().splitlines()[-1]) == {
        "routes": {
            "tracely.audit_start": "audits",
            "tracely.audit_tick": "audits",
            "tracely.audit_scan": "audits",
            "tracely.process_otlp": "ingestion",
        },
        # What a worker started without `-Q` consumes, even after this process routed audit
        # tasks (the beat watchdog does, on that worker): routing must not add the audit queue.
        "consumes": ["ingestion"],
    }
