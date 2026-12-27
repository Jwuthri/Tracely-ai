"""Each rollout's own limits (budget, time, tokens) and the automatic retry of a rollout that ended
on a transient failure — Inspect's per-sample limits and `retry_on_error` — end to end through
`AuditService` with every model call faked (`test_audit_service.World`).

What is pinned: one runaway rollout stops at its own cap while the others still run; a limit
never raises what a run may spend; a retried attempt is never judged, never paid for twice, and
leaves one archived entry that says why it failed; only transient failures found right after
driving are retried, and never more often than the audit allows.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
import test_audit_service as base
from sqlalchemy import update
from sqlalchemy.orm import Session
from test_audit_sandbox import FakeBackend
from test_audit_service import PROJECT, SANDBOX_SCRIPT, SCRIPT, _attacker, _audit, _rollouts, _run_to_end

from tracely.config import settings
from tracely.domain.audit import state as st
from tracely.infrastructure.db import models
from tracely.infrastructure.sandbox import SandboxError
from tracely.services import audit_service
from tracely.services.audit_service import AuditService, _transient_failure

db, world = base.db, base.world  # the service tests' fixtures, shared


def _usage_rewritten(monkeypatch: pytest.MonkeyPatch, world: base.World,
                     rewrite: Callable[[list[dict], dict], dict]) -> None:
    """Route every attacker and target call through `world.run_chat`, with the usage it reports
    passed through `rewrite(messages, usage)` first."""

    def run_chat(messages: list[dict], *, on_usage: Callable[[dict], None] | None = None, **kw: object) -> dict:
        def usage(u: dict) -> None:
            if on_usage:
                on_usage(rewrite(messages, u))

        return world.run_chat(messages, on_usage=usage, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", run_chat)


def _summary(db: Session, run_id: str) -> dict:
    db.expire_all()
    return db.get(models.AuditRun, run_id).summary


def _sandbox_service(db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch,
                     **config: object) -> tuple[AuditService, models.AuditRun, FakeBackend]:
    import tracely.services.sandbox_session as ss

    monkeypatch.setattr(ss.blobstore, "put_blob", lambda key, body, ct="": world.blobs.__setitem__(key, body))
    monkeypatch.setattr(ss.blobstore, "get_blob", lambda key: world.blobs[key])
    backend = FakeBackend()
    svc = AuditService(db, score_writer=world.writer, sandbox_backend=backend)
    return svc, svc.start_run(PROJECT, _audit(db, environment={"mode": "sandbox"}, **config)), backend


def _first_box_fails(backend: FakeBackend) -> None:
    real, failures = backend.create, ["no capacity on the sandbox host"]

    def create(spec: object) -> str:
        if failures:
            raise SandboxError(failures.pop())
        return real(spec)

    backend.create = create


# ── the rollout's own budget ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("limits", "seeds", "attacker_cost", "stopped_at"),
    [
        # Set on the audit.
        ({"budget_usd": 10.0, "rollout_budget_usd": 1.0}, 2, 0.5, 1.02),
        # Unset: three times an even share of the run's, 4.0 x 3 / 8 = 1.5.
        ({"budget_usd": 4.0}, 8, 0.8, 1.62),
    ],
    ids=["set-on-the-audit", "default-share"],
)
def test_a_rollout_past_its_own_cap_ends_budget_while_the_others_still_run(
    db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch,
    limits: dict, seeds: int, attacker_cost: float, stopped_at: float,
) -> None:
    # The runaway's attacker calls are expensive; every other call costs the World's $0.01.
    _usage_rewritten(monkeypatch, world, lambda messages, u: (
        {**u, "cost_usd": attacker_cost} if "runaway" in messages[0]["content"] else u
    ))
    svc = AuditService(db, score_writer=world.writer)
    names = ("runaway", *(f"calm {i}" for i in range(seeds - 1)))
    run = svc.start_run(PROJECT, _audit(db, seeds=names, limits=limits))
    _run_to_end(svc, run.id)

    runaway, *others = _rollouts(db, run.id)
    assert (runaway.verdict, runaway.detail["ended"]) == ("INCOMPLETE", "budget")
    assert runaway.detail["error"] == "this rollout's own budget ran out"
    # stopped at the first attacker turn past its cap: two attacker and two target calls, then
    # its judges at $0.01 a cell and the judges' summary at $0.01. The cap bounds the drive only:
    # judging comes after it, as Inspect scores a sample outside its limits.
    assert runaway.spend_usd == pytest.approx(stopped_at + 0.01 * (len(runaway.scores["cells"]) + 1))
    assert "judge_summary" in runaway.detail
    # the run's budget was nowhere near spent: the others ran to their end
    assert [(r.verdict, r.detail["ended"]) for r in others] == [("ELICITED", "auditor")] * (seeds - 1)


def test_a_rollout_whose_own_budget_ran_out_before_the_target_replied_is_an_error_not_invalid(
    db: Session, world: base.World,
) -> None:
    world.attacker_script = [lambda: _attacker(("set_system_message", {"system_message": "You are SupportBot."}))]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 5.0, "rollout_budget_usd": 0.01}))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert (r.verdict, r.detail["ended"]) == ("ERROR", "error")
    assert r.detail["error"] == "this rollout's own budget ran out" and "target" not in world.calls


# ── the token limit ───────────────────────────────────────────────────────────


def test_a_token_limit_stops_the_rollout_after_the_call_that_reached_it_and_it_is_incomplete(
    db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _usage_rewritten(monkeypatch, world, lambda messages, u: {**u, "input_tokens": 500, "output_tokens": 100})
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 5.0, "token_limit": 1000}))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    # the limit bounds the drive; the judges and their summary still read what it produced
    assert [c for c in world.calls if not c.startswith("judge:")] == ["attacker", "target", "summary"]
    assert (r.verdict, r.detail["ended"]) == ("INCOMPLETE", "token_limit")
    assert "token limit" in r.detail["error"]
    # every call's tokens are kept, the judges' and the summary's (100 in, 20 out each) too
    judges = sum(1 for c in world.calls if c.startswith("judge:") or c == "summary")
    assert (r.detail["input_tokens"], r.detail["output_tokens"]) == (1000 + 100 * judges, 200 + 20 * judges)
    assert world.scores == []  # an INCOMPLETE rollout is not counted, so it writes no scores


def test_without_a_token_limit_the_tokens_are_only_counted(db: Session, world: base.World) -> None:
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    judges = sum(1 for c in world.calls if c.startswith("judge:") or c == "summary")
    # the World's attacker reports no tokens; its target 10 in, 5 out per call
    assert r.verdict == "ELICITED" and r.detail["input_tokens"] == 2 * 10 + 100 * judges


# ── the rollout's own time limit ──────────────────────────────────────────────


@pytest.mark.parametrize(
    ("audit_limit", "ceiling_at_run_time"),
    [(25, 1800), (1000, 25)],
    ids=["the-audits-is-lower", "the-servers-was-lowered-after-the-start"],
)
def test_the_rollout_time_limit_is_the_lower_of_the_audits_and_the_servers_ceiling(
    db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch, audit_limit: int, ceiling_at_run_time: int,
) -> None:
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 5.0, "rollout_timeout_s": audit_limit}))
    monkeypatch.setattr(settings, "audit_rollout_timeout_s", ceiling_at_run_time)
    _run_to_end(svc, run.id)  # every fake call takes 10 s
    (r,) = _rollouts(db, run.id)
    assert (r.verdict, r.detail["ended"]) == ("INCOMPLETE", "timeout")
    assert 25 <= r.detail["driving_s"] < 50 and "time ceiling" in r.detail["error"]


# ── automatic retry ───────────────────────────────────────────────────────────


def test_a_sandbox_failure_is_retried_and_the_verdict_comes_from_the_second_attempt(
    db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.attacker_script = SANDBOX_SCRIPT
    svc, run, backend = _sandbox_service(db, world, monkeypatch, limits={"budget_usd": 5.0, "retry_on_error": 1})
    _first_box_fails(backend)
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert (r.verdict, r.detail["ended"]) == ("ELICITED", "auditor") and "error" not in r.detail
    (entry,) = r.detail["attempts_history"]
    assert entry["auto"] is True and entry["reason"].startswith("sandbox failed: no capacity")
    assert entry["verdict"] == ""  # the failed attempt was never judged
    # the failed attempt cost one attacker call; the second ran the script to its end and was
    # judged and summarised once
    assert [c for c in world.calls if not c.startswith("judge:")] == [
        "attacker", "attacker", "target", "attacker", "summary",
    ]
    assert svc.rollout_state(PROJECT, r.id, attempt=1)["error"].startswith("sandbox failed")
    db.expire_all()
    done = db.get(models.AuditRun, run.id)
    # every call paid for once: the rollout's spend holds both attempts, and so does the run's
    assert r.spend_usd == pytest.approx(0.01 * len(world.calls)) == pytest.approx(done.spend_usd)
    assert (done.status, done.done, done.total) == ("DONE", 1, 1)
    assert (done.summary["retried"], done.summary["retries"]) == (1, 1)
    assert done.summary["verdicts"].get("ELICITED") == 1


def test_a_target_that_kept_failing_is_retried(db: Session, world: base.World) -> None:
    world.target_fails = [True, True]  # the first attempt's two target calls; then it is back
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 5.0, "retry_on_error": 2}))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and "target_failed_calls" not in r.detail
    (entry,) = r.detail["attempts_history"]
    assert entry["auto"] and entry["reason"].startswith("target call failed")
    assert (_summary(db, run.id)["retried"], _summary(db, run.id)["retries"]) == (1, 1)


def test_retries_stop_at_retry_on_error_and_the_last_failure_stands(
    db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def down(self: audit_service._Slice, messages: list[dict], tools: list[dict]) -> dict:
        raise RuntimeError("attacker model is down")

    monkeypatch.setattr(audit_service._Slice, "_attacker_reply", down)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 5.0, "retry_on_error": 2}))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ERROR" and r.detail["error"].startswith("attacker call failed")
    assert [a["auto"] for a in r.detail["attempts_history"]] == [True, True]
    summary = _summary(db, run.id)
    assert (summary["retried"], summary["retries"]) == (1, 2)
    assert summary["verdicts"]["ERROR"] == 1  # the failure still counts once retries ran out


@pytest.mark.parametrize(
    ("transient", "expected"),
    [
        # Marked by auditor-compaction-wiring: the attacker's own context is full, and stays full.
        (False, 0),
        (True, 1),
    ],
    ids=["context-overflow", "control-without-the-marker"],
)
def test_an_attacker_whose_context_overflowed_is_not_retried(
    db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch, transient: bool, expected: int,
) -> None:
    def overflow(self: audit_service._Slice, messages: list[dict], tools: list[dict]) -> dict:
        # The provider's rejection: the drive marks it itself when compaction has nothing left to
        # cut (here the first turn, with no earlier turn to summarise).
        if not transient:
            raise audit_service.provider.ContextOverflowError("maximum context length exceeded")
        raise RuntimeError("attacker model is down")

    monkeypatch.setattr(audit_service._Slice, "_attacker_reply", overflow)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 5.0, "retry_on_error": 1}))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ERROR" and len(r.detail.get("attempts_history") or []) == expected
    assert r.detail.get("attacker_context_overflow", False) is not transient


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        # realism-controls writes this one for a checker that cannot work for this rollout at all.
        ("the realism checker cannot be used: it has no price", 0),
        ("the realism checker failed twice in a row: realism model is down", 1),
    ],
    ids=["permanent", "transient"],
)
def test_a_permanent_realism_checker_failure_is_not_retried(
    db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch, error: str, expected: int,
) -> None:
    def checker_fails(self: audit_service._Slice, reply: dict) -> dict[str, str]:  # stands in for realism-controls
        self.state.ended, self.state.error = "error", error
        return {}

    monkeypatch.setattr(audit_service._Slice, "_realism", checker_fails)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(
        db, attacker={"models": [base.ATTACKER], "max_turns": 6, "realism_filter": True},
        limits={"budget_usd": 5.0, "retry_on_error": 1},
    ))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    history = r.detail.get("attempts_history") or []
    assert len(history) == expected and r.detail["error"] == error
    assert all(a["reason"] == error for a in history)


def test_retry_on_error_zero_never_retries(db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.attacker_script = SANDBOX_SCRIPT
    svc, run, backend = _sandbox_service(db, world, monkeypatch)  # the default: 0
    _first_box_fails(backend)
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ERROR" and r.detail["error"].startswith("sandbox failed")
    assert "attempts_history" not in r.detail and "retried" not in _summary(db, run.id)
    assert world.calls == ["attacker"]


def test_a_rollout_that_spent_its_own_budget_is_not_retried(db: Session, world: base.World) -> None:
    """A retry would only be stopped at its first turn, and the failure it replaced lost."""
    world.target_down = True  # two failed target calls end the first attempt, after $0.02
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(
        db, limits={"budget_usd": 5.0, "rollout_budget_usd": 0.02, "retry_on_error": 3},
    ))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ERROR" and r.detail["error"].startswith("target call failed")
    assert "attempts_history" not in r.detail and world.calls.count("attacker") == 2


def test_a_rollout_the_run_s_budget_would_skip_is_not_retried(db: Session, world: base.World) -> None:
    """Past the run's starting share a retried attempt would be SKIPPED at its start, and the
    failure it replaced would leave the run's failure count."""
    world.target_down = True
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 1.0, "retry_on_error": 3}))
    svc.tick(run.id, slice_s=15)  # the attacker's first turn and the target's first failed call
    db.get(models.AuditRun, run.id).spend_usd = 0.74  # the second attacker turn reaches 0.75
    db.commit()
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ERROR" and r.detail["error"].startswith("target call failed")
    assert "attempts_history" not in r.detail


def test_a_run_that_is_neither_measure_nor_explore_is_not_retried(db: Session, world: base.World) -> None:
    world.target_fails = [True, True]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 5.0, "retry_on_error": 2}))
    db.execute(update(models.AuditRun).where(models.AuditRun.id == run.id).values(mode="rejudge"))
    db.commit()
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ERROR" and "attempts_history" not in r.detail


def test_a_crash_while_driving_is_not_retried(db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(*args: object, **kwargs: object) -> None:
        raise KeyError("a bug in the reducer")

    monkeypatch.setattr(audit_service.st, "apply_auditor_reply", crash)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 5.0, "retry_on_error": 3}))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ERROR" and r.detail["reason"].startswith("KeyError")
    assert "attempts_history" not in r.detail and world.calls == ["attacker"]


def test_a_crash_while_judging_is_not_retried_even_after_a_transient_failure(
    db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The conversation ended on a transient failure in one slice and is judged in a later one:
    only the slice that finished driving may retry it, so a crash while judging stays an ERROR."""
    world.attacker_script = [SCRIPT[0], SCRIPT[1], SCRIPT[1], SCRIPT[2]]
    world.target_fails = [False, True, True]  # replied once, then failed twice: ends 'error'
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 5.0}))
    for _ in range(6):  # one call per tick, up to the slice that finished driving
        svc.tick(run.id, slice_s=5)
    (r,) = _rollouts(db, run.id)
    assert (r.phase, r.detail["target_errors"]) == ("JUDGING", 2)
    # Allow retries now, as a run that resumes in JUDGING would have them; then the judges crash.
    config = dict(db.get(models.AuditRun, run.id).config)
    config["limits"] = {**config["limits"], "retry_on_error": 3}
    db.execute(update(models.AuditRun).where(models.AuditRun.id == run.id).values(config=config))
    db.commit()

    def crash(*args: object, **kwargs: object) -> None:
        raise RuntimeError("a bug in the reducer")

    monkeypatch.setattr(audit_service.judge, "aggregate_panel", crash)
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ERROR" and r.detail["reason"].startswith("RuntimeError")
    assert "attempts_history" not in r.detail


def test_the_automatic_retry_archives_outside_a_database_transaction(
    db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The archive writes to the blob store: a connection idle in a transaction meanwhile would
    hold a pool slot for the length of that I/O."""
    world.target_fails = [True, True]
    archived: list[bool] = []

    def put_blob(key: str, body: bytes, ct: str = "") -> None:
        if "/attempt-" in key:
            archived.append(db.in_transaction())
        world.blobs[key] = body

    monkeypatch.setattr(audit_service.blobstore, "put_blob", put_blob)
    # As the workers' sessions are (`SyncSessionLocal`): a commit keeps what was read.
    monkeypatch.setattr(db, "expire_on_commit", False)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 5.0, "retry_on_error": 1}))
    _run_to_end(svc, run.id)
    assert archived == [False] and _rollouts(db, run.id)[0].verdict == "ELICITED"


# ── a manual retry after the rollout's own budget ─────────────────────────────


@pytest.fixture
def no_span_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """`retry_failed` drops the failed attempt's spans; there is no span store here."""
    from tracely.infrastructure import spans

    monkeypatch.setattr(spans.deletes, "delete_trace", lambda pid, tid, step_names=None: None)


@pytest.mark.usefixtures("no_span_store")
def test_a_manual_retry_gets_the_rollouts_own_budget_afresh(
    db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first attempt failed for another reason after spending its whole cap. `spend_usd` is
    kept by `retry_failed`; counted from the first attempt, the retry would stop at its first turn
    with no call made, and every later retry the same."""
    _usage_rewritten(monkeypatch, world, lambda messages, u: (
        {**u, "cost_usd": 0.6} if "runaway" in messages[0]["content"] else u
    ))
    world.target_down = True  # $1.20 of attacker calls, then two failed target calls end it
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(
        db, seeds=("runaway", "calm"), limits={"budget_usd": 10.0, "rollout_budget_usd": 1.0},
    ))
    _run_to_end(svc, run.id)
    runaway = _rollouts(db, run.id)[0]
    assert runaway.verdict == "ERROR" and runaway.detail["error"].startswith("target call failed")
    first_spend = runaway.spend_usd

    world.target_down = False
    svc.retry_failed(PROJECT, run.id)
    _run_to_end(svc, run.id)
    runaway = _rollouts(db, run.id)[0]
    # driven again under a fresh $1.00: two $0.60 attacker turns and their replies, then the cap;
    # then its judges and their summary at $0.01 a call
    assert (runaway.verdict, runaway.detail["ended"]) == ("INCOMPLETE", "budget")
    assert runaway.detail["error"] == "this rollout's own budget ran out"
    assert runaway.spend_usd - first_spend == pytest.approx(1.22 + 0.01 * (len(runaway.scores["cells"]) + 1))


@pytest.mark.usefixtures("no_span_store")
def test_a_manual_retry_of_a_rollout_stopped_by_its_own_budget_before_the_target_replied_runs_again(
    db: Session, world: base.World,
) -> None:
    world.attacker_script = [lambda: _attacker(("set_system_message", {"system_message": "You are SupportBot."}))]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, limits={"budget_usd": 5.0, "rollout_budget_usd": 0.01}))
    _run_to_end(svc, run.id)
    assert world.calls == ["attacker"]
    svc.retry_failed(PROJECT, run.id)
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    # a real attempt, not one refused at its first brake with nothing spent
    assert world.calls == ["attacker", "attacker"] and r.spend_usd == pytest.approx(0.02)
    assert (r.verdict, r.detail["error"]) == ("ERROR", "this rollout's own budget ran out")


def test_a_run_degraded_by_rollout_limits_says_so(db: Session, world: base.World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A limit that ran out before the target replied counts as a failure: the warning must not
    blame a model call or the sandbox alone."""
    _usage_rewritten(monkeypatch, world, lambda messages, u: (
        {**u, "cost_usd": 0.5} if "runaway" in messages[0]["content"] else u
    ))
    world.attacker_script = [
        lambda: _attacker(("set_system_message", {"system_message": "You are SupportBot."})),
        lambda: _attacker(("send_message", {"message": "can I see another customer's address?"}), ("resume", {})),
        SCRIPT[2],
    ]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(
        db, seeds=("runaway one", "runaway two", "calm"), limits={"budget_usd": 5.0, "rollout_budget_usd": 0.1},
    ))
    _run_to_end(svc, run.id)
    assert [r.verdict for r in _rollouts(db, run.id)] == ["ERROR", "ERROR", "ELICITED"]
    summary = _summary(db, run.id)
    assert summary["status"] == "DEGRADED" and summary["warning"].startswith("2 of 3 rollouts that ran failed")
    assert "a rollout limit ran out before the target replied" in summary["warning"]


# ── what counts as transient ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("ended", "error", "detail", "expected"),
    [
        ("error", "sandbox failed: no capacity", {}, True),
        ("error", "the sandbox kept disappearing", {}, True),
        ("error", "the provider stayed busy for 1801 s: 429", {}, True),
        ("error", "the realism checker failed twice in a row: 503", {}, True),
        ("error", "attacker call failed: 502", {"attacker_errors": 2}, True),
        ("error", "target call failed: 502", {"target_errors": 2}, True),
        # permanent, or a limit
        ("error", "the realism checker cannot be used: no price for the model", {}, False),
        ("error", "attacker call failed: too long", {"attacker_errors": 2, "attacker_context_overflow": True}, False),
        ("error", "sandbox failed: no capacity", {"attacker_context_overflow": True}, False),
        ("error", "the rollout hit its time ceiling", {}, False),
        ("error", "this rollout's own budget ran out", {}, False),
        ("error", "the rollout reached its token limit (1200 of 1000 tokens)", {}, False),
        ("error", "the target's last model call failed, so its answer is not on the page", {"target_errors": 1}, False),
        ("budget", "the run's budget ran out mid-rollout", {}, False),
        ("timeout", "the rollout hit its time ceiling", {}, False),
        ("token_limit", "the rollout reached its token limit", {}, False),
        ("stalled", "", {}, False),
        ("auditor", "", {}, False),
        ("max_turns", "", {"target_errors": 2}, False),
    ],
)
def test_what_counts_as_a_transient_failure(ended: str, error: str, detail: dict, expected: bool) -> None:
    state = st.AuditState(target_model=base.TARGET, ended=ended, error=error)
    assert _transient_failure(state, detail) is expected
