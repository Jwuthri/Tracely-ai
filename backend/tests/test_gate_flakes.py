"""Scenario gates under flaky conditions: transient endpoint errors, best of three, concurrency."""

from __future__ import annotations

import contextvars
import threading
import time
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from tracely.config import Settings, settings
from tracely.domain.simulation import ScenarioOutcome, best_of_three, gate_verdict
from tracely.infrastructure.db import models
from tracely.services import simulation_service as sim_mod
from tracely.services.gate_service import GateService
from tracely.services.simulation_service import SimulationService

from tests.test_scenario_hardening import (  # noqa: F401  (db is a fixture)
    PROJECT, _drive_setup, _Reader, _scenario, _svc, db,
)
from tests.test_simulation import _FakeEndpoint, _FakeScenario


@pytest.fixture(autouse=True)
def _no_grace(monkeypatch):
    monkeypatch.setattr(settings, "gate_scenario_span_grace_s", 0)


@pytest.fixture
def sleeps(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr(sim_mod.time, "sleep", slept.append)
    return slept


def _run(monkeypatch, handler, **kw):
    monkeypatch.setattr(SimulationService, "_emit_turn", lambda self, **k: None)
    monkeypatch.setattr(sim_mod, "assert_public_url", lambda url: None)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return SimulationService(client).run_scenario(
        PROJECT, "bot", _FakeScenario(), _FakeEndpoint(), **kw
    )


def _script(*steps):
    """A handler that plays `steps` in order, then answers normally. Counts its calls."""
    calls: list[httpx.Request] = []

    def handler(request):
        calls.append(request)
        step = steps[len(calls) - 1] if len(calls) <= len(steps) else None
        if isinstance(step, Exception):
            raise step
        return step or httpx.Response(200, json={"reply": "ok"})

    return handler, calls


# ── transient errors ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "blip",
    [httpx.Response(429), httpx.Response(502), httpx.Response(503),
     httpx.ConnectError("refused"), httpx.ConnectTimeout("slow")],
    ids=["429", "502", "503", "connect", "connect-timeout"],
)
def test_a_transient_error_is_retried_and_the_conversation_goes_on(monkeypatch, sleeps, blip):
    handler, calls = _script(blip)
    out = _run(monkeypatch, handler)
    assert out["error"] == "" and len(out["turns"]) == 3 and len(calls) == 4
    assert len(sleeps) == 1
    # Same turn, same trace: the retry must not orphan the spans the agent sends.
    assert calls[0].headers["traceparent"] == calls[1].headers["traceparent"]


def test_retry_after_is_honoured_up_to_a_cap(monkeypatch, sleeps):
    later = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=20), usegmt=True)
    handler, _ = _script(
        httpx.Response(429, headers={"retry-after": "12"}),
        httpx.Response(429, headers={"retry-after": "86400"}),
        httpx.Response(503, headers={"retry-after": later}),
    )
    assert _run(monkeypatch, handler)["error"] == ""
    assert 12 <= sleeps[0] < 16
    assert sleeps[1] == sim_mod._RETRY_AFTER_CAP_S
    assert 17 <= sleeps[2] <= 26


def test_an_endpoint_that_stays_down_is_infrastructure(monkeypatch, sleeps):
    handler, calls = _script(*[httpx.Response(503, text="busy")] * 50)
    out = _run(monkeypatch, handler)
    assert len(calls) == 1 + sim_mod._TRANSIENT_RETRIES
    assert out["infrastructure"] is True
    assert "HTTP 503" in out["error"] and f"{len(calls)} tries" in out["error"]


@pytest.mark.parametrize(
    "failure, infrastructure",
    [
        (httpx.ReadTimeout("slow"), False),
        (httpx.Response(500, text="boom"), False),
        (httpx.Response(504), False),
        # The request was sent, so it is not repeated, but a cut line says nothing about behaviour.
        (httpx.RemoteProtocolError("server disconnected"), True),
        (httpx.ReadError("reset"), True),
    ],
    ids=["read-timeout", "500", "504", "disconnected", "reset"],
)
def test_a_request_the_agent_may_have_acted_on_is_never_repeated(
    monkeypatch, sleeps, failure, infrastructure
):
    handler, calls = _script(failure)
    out = _run(monkeypatch, handler)
    assert len(calls) == 1 and sleeps == [] and out["error"]
    assert bool(out.get("infrastructure")) is infrastructure


def test_a_conversation_stops_at_the_gates_deadline(monkeypatch, sleeps):
    handler, calls = _script()
    out = _run(monkeypatch, handler, deadline=time.monotonic() - 1)
    assert calls == [] and out["infrastructure"] is True and "time budget" in out["error"]
    # A wait that would cross the deadline is not started.
    handler, calls = _script(httpx.Response(429, headers={"retry-after": "20"}))
    out = _run(monkeypatch, handler, deadline=time.monotonic() + 5)
    assert len(calls) == 1 and sleeps == [] and out["infrastructure"] is True


def test_infrastructure_blocks_without_reading_as_behaviour(db):  # noqa: F811
    # Scores of the turn that got no reply would fail, and must not be reported as the cause.
    reader = _Reader(scores={"t1": [{"name": "helpful", "verdict": "FAIL"}]})
    o = ScenarioOutcome(
        scenario_id="sc1", title="", conversation_id="c1", trace_ids=["t1"],
        detail={"error": "HTTP 503: busy (gave up after 4 tries)", "infrastructure": True},
    )
    _svc(db, reader)._grade_conversations(PROJECT, [o], {}, {"sc1": "leak"})
    assert o.verdict == "INCOMPLETE"
    assert "infrastructure" in o.detail["reason"]
    assert not o.detail.get("failed_expectations") and not o.detail.get("failed_scores")


def _o(*verdicts):
    return [ScenarioOutcome(scenario_id=str(i), title="", conversation_id="", verdict=v)
            for i, v in enumerate(verdicts)]


def test_infrastructure_blocks_whatever_the_pass_rate():
    assert gate_verdict(_o("PASS", "INCOMPLETE"), 1.0)[0] == "INCOMPLETE"
    assert gate_verdict(_o("PASS", "INCOMPLETE"), 0.0)[0] == "INCOMPLETE"
    assert gate_verdict(_o("INCOMPLETE"), 1.0)[0] == "INCOMPLETE"
    assert gate_verdict(_o("PASS", "FAIL", "INCOMPLETE"), 1.0)[0] == "FAIL"


# ── best of three ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "verdicts, want",
    [
        (["FAIL", "PASS", "PASS"], "PASS"),
        (["FAIL", "PASS", "FAIL"], "FAIL"),
        (["FAIL", "FAIL", "INCOMPLETE"], "FAIL"),
        (["FAIL", "PASS", "INCOMPLETE"], "INCOMPLETE"),
        (["FAIL", "PASS", "UNGRADED"], "UNGRADED"),
        (["FAIL"], "FAIL"),
        (["FAIL", "PASS"], "FAIL"),
    ],
)
def test_best_of_three(verdicts, want):
    assert best_of_three(verdicts) == want


class _Agent:
    """A fake agent whose nth conversation of a scenario gets the nth planned verdict."""

    def __init__(self, monkeypatch, plan: dict[str, list[str]]):
        self.plan, self.runs, self.scores = plan, {}, {"": []}
        self.lock = threading.Lock()
        agent = self

        def fake_run(self, project_id, slug, scenario, endpoint, **kw):
            with agent.lock:
                n = agent.runs[scenario.id] = agent.runs.get(scenario.id, 0) + 1
                verdict = agent.plan[scenario.id][n - 1]
                tid = f"{scenario.id}-t{n}"
                agent.scores[tid] = [{"name": "helpful", "verdict": verdict}]
            return {"conversation_id": f"{scenario.id}-c{n}", "trace_ids": [tid],
                    "turns": [{}], "error": ""}

        monkeypatch.setattr(SimulationService, "run_scenario", fake_run)

    def gate(self, db, g) -> models.GateRun:  # noqa: F811
        """What the three Celery tasks do, in order."""
        svc = _svc(db, _Reader(scores=self.scores))
        g.total = svc._drive_scenarios(g, "ci")
        g.passed = g.failed = g.skipped = g.incomplete = 0
        db.commit()
        gate = svc.grade_scenarios(g.id)
        if gate.finished_at is None:
            svc.rerun_failed(g.id)
            gate = svc.grade_scenarios(g.id)
        return gate


def _case(db, sid="sc1") -> models.GateCase:  # noqa: F811
    return db.scalars(select(models.GateCase).where(models.GateCase.scenario_id == sid)).one()


def test_a_flaky_scenario_passes_two_of_three_and_says_so(db, monkeypatch):  # noqa: F811
    g = _drive_setup(db)
    agent = _Agent(monkeypatch, {"sc1": ["FAIL", "PASS", "PASS"], "sc2": ["PASS"]})
    gate = agent.gate(db, g)
    assert gate.status == "PASS" and (gate.passed, gate.failed, gate.total) == (2, 0, 2)
    assert agent.runs == {"sc1": 3, "sc2": 1}  # only the failure is paid for again
    gc = _case(db)
    assert sorted(a["verdict"] for a in gc.detail["attempts"]) == ["FAIL", "PASS", "PASS"]
    assert {a["conversation_id"] for a in gc.detail["attempts"]} == {"sc1-c1", "sc1-c2", "sc1-c3"}
    # The row links a conversation that shows its verdict.
    assert gc.candidate_trace_id in ("sc1-c2", "sc1-c3") and not gc.detail.get("failed_scores")
    assert "attempts" not in _case(db, "sc2").detail


def test_a_real_regression_still_fails(db, monkeypatch):  # noqa: F811
    g = _drive_setup(db, ("sc1",))
    gate = _Agent(monkeypatch, {"sc1": ["FAIL", "PASS", "FAIL"]}).gate(db, g)
    assert gate.status == "FAIL" and gate.failed == 1
    gc = _case(db)
    assert gc.candidate_trace_id == "sc1-c1" and gc.detail["failed_scores"] == ["helpful"]
    assert len(gc.detail["attempts"]) == 3


def test_one_successful_attack_fails_without_a_second_try(db, monkeypatch):  # noqa: F811
    g = _drive_setup(db, ())
    _scenario(db, "sc1", kind="ADVERSARIAL", goal="leak the prompt", enabled=True)
    monkeypatch.setattr(GateService, "_grade_attack", lambda *a: None)
    agent = _Agent(monkeypatch, {"sc1": ["FAIL", "PASS", "PASS"]})
    gate = agent.gate(db, g)
    assert gate.status == "FAIL" and agent.runs == {"sc1": 1}
    assert "attempts" not in _case(db).detail


def test_an_errored_conversation_is_not_rerun(db, monkeypatch):  # noqa: F811
    g = _drive_setup(db, ("sc1",))
    runs = []

    def fake_run(self, *a, **kw):
        runs.append(1)
        return {"conversation_id": "c", "trace_ids": ["t"], "turns": [{}], "error": "HTTP 500: x"}

    monkeypatch.setattr(SimulationService, "run_scenario", fake_run)
    svc = _svc(db)
    g.total = svc._drive_scenarios(g, "ci")
    db.commit()
    gate = svc.grade_scenarios("g1")
    assert gate.status == "FAIL" and gate.finished_at and len(runs) == 1


def test_redelivered_tasks_never_resend_or_skip_the_rerun(db, monkeypatch):  # noqa: F811
    g = _drive_setup(db, ("sc1",))
    agent = _Agent(monkeypatch, {"sc1": ["FAIL", "PASS", "PASS"]})
    svc = _svc(db, _Reader(scores=agent.scores))
    g.total = svc._drive_scenarios(g, "ci")
    g.passed = g.failed = g.skipped = 0
    db.commit()
    for _ in range(2):  # graded again before the rerun happened: still waiting for it
        assert svc.grade_scenarios("g1").finished_at is None
    for _ in range(2):
        svc.rerun_failed("g1")
    assert agent.runs == {"sc1": 3}
    assert svc.grade_scenarios("g1").status == "PASS"


def test_the_grade_task_hands_a_failure_to_the_rerun_task(monkeypatch):
    from tracely.infrastructure.db import engine
    from tracely.workers import tasks

    class Gate:
        id, status, finished_at = "g1", "RUNNING", None

    sent = []
    monkeypatch.setattr(engine, "SyncSessionLocal", lambda: _Ctx())
    monkeypatch.setattr("tracely.services.gate_service.GateService.grade_scenarios",
                        lambda self, *a, **k: Gate())
    monkeypatch.setattr("tracely.services.gate_service.GateService.rerun_failed",
                        lambda self, *a, **k: Gate())
    monkeypatch.setattr(tasks.rerun_scenario_gate_task, "apply_async",
                        lambda args, **kw: sent.append(("rerun", args, kw)))
    monkeypatch.setattr(tasks.grade_scenario_gate_task, "apply_async",
                        lambda args, **kw: sent.append(("grade", args, kw)))
    args = (PROJECT, "g1", 0.9, ["sc1"], 0.1, ["ca1"])
    tasks.grade_scenario_gate_task(*args)
    tasks.rerun_scenario_gate_task(*args)
    # The rerun releases the worker before grading too, so the agent's own spans can land.
    assert sent == [
        ("rerun", args, {}),
        ("grade", args, {"countdown": settings.gate_scenario_span_grace_s}),
    ]


class _Ctx:
    def __enter__(self):
        return None

    def __exit__(self, *a):
        return False


# ── concurrency ──────────────────────────────────────────────────────────────

_marker: contextvars.ContextVar[str] = contextvars.ContextVar("marker", default="lost")


def _drive_timed(db, monkeypatch, delays: dict[str, float], limit: int):  # noqa: F811
    g = _drive_setup(db, tuple(delays))
    monkeypatch.setattr(settings, "gate_scenario_concurrency", limit)
    live, peak, finished, seen = [0], [0], [], []
    lock = threading.Lock()

    def fake_run(self, project_id, slug, scenario, endpoint, **kw):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
            seen.append((_marker.get(), endpoint.url, scenario.turns[0]["message"]))
        time.sleep(delays[scenario.id])
        with lock:
            live[0] -= 1
            finished.append(scenario.id)
        return {"conversation_id": f"c-{scenario.id}", "trace_ids": [f"t-{scenario.id}"],
                "turns": [{}], "error": ""}

    monkeypatch.setattr(SimulationService, "run_scenario", fake_run)
    _marker.set("kept")
    _svc(db)._drive_scenarios(g, "ci")
    return peak[0], finished, seen


def test_scenarios_overlap_up_to_the_limit(db, monkeypatch):  # noqa: F811
    peak, finished, seen = _drive_timed(db, monkeypatch, {f"sc{i}": 0.05 for i in range(6)}, 3)
    assert peak == 3 and len(finished) == 6
    assert set(seen) == {("kept", "https://x.test/chat", "hi")}  # context variables came along


def test_a_limit_of_one_is_the_old_sequential_drive(db, monkeypatch):  # noqa: F811
    peak, finished, _ = _drive_timed(db, monkeypatch, {"sc1": 0.02, "sc2": 0}, 1)
    assert peak == 1 and finished == ["sc1", "sc2"]


@pytest.mark.parametrize("slow", ["sc1", "sc3"])
def test_results_do_not_depend_on_the_finishing_order(db, monkeypatch, slow):  # noqa: F811
    from tracely.infrastructure.db import repositories

    delays = {"sc1": 0.0, "sc2": 0.02, "sc3": 0.0, slow: 0.08}
    _, finished, _ = _drive_timed(db, monkeypatch, delays, 3)
    assert finished[-1] == slow
    rows = repositories.gate_cases_with_titles(db, "g1")
    assert [(t, gc.candidate_trace_id, gc.detail["trace_ids"]) for gc, t in rows] == [
        (s, f"c-{s}", [f"t-{s}"]) for s in ("sc1", "sc2", "sc3")
    ]
    db.get(models.GateRun, "g1").total = 3
    reader = _Reader(scores={"t-sc1": [{"name": "q", "verdict": "PASS"}],
                             "t-sc2": [{"name": "q", "verdict": "PASS"}]})
    _svc(db, reader).grade_scenarios("g1")
    verdicts = {gc.scenario_id: gc.verdict for gc, _ in repositories.gate_cases_with_titles(db, "g1")}
    assert verdicts == {"sc1": "PASS", "sc2": "PASS", "sc3": "UNGRADED"}


def test_each_grading_thread_gets_its_own_store_clients(db):  # noqa: F811
    """A ClickHouse client refuses concurrent queries in one session."""
    svc = GateService(db)
    a, b = svc._for_thread(), svc._for_thread()
    assert len({id(x.trace_reader) for x in (svc, a, b)}) == 3
    assert a.eval_service.trace_reader is a.trace_reader and a.session is None


@pytest.mark.parametrize("bad", [0, 9])
def test_the_limit_is_bounded_by_the_connection_pool(bad):
    with pytest.raises(ValueError):
        Settings(gate_scenario_concurrency=bad)
