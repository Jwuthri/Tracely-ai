"""Retrying the failed rollouts of a finished run, inside the same run (Inspect's `eval_retry`).

After a provider outage only what failed runs again: the rollouts that completed keep their
verdicts and are not paid for twice, and the run's summary counts every rollout once. A retried
rollout starts as if new, so nothing of its failed attempt (judge cells, emitted spans, sandbox
snapshots, a lease, the lost-lease counter) can leak into the new one — but the old transcript is
kept and named in `detail.attempts_history`. Every model call is faked.
"""

from __future__ import annotations

import json
import math

import pytest
import test_audit_runs_api as runs_api
import test_audit_service as base
import test_mcp_server as mcp_tests
from sqlalchemy.orm import Session
from test_audit_service import PROJECT, _audit, _rollouts, _run_to_end

from tracely.auth import tokens
from tracely.config import settings
from tracely.domain.audit import seeds
from tracely.domain.audit.config import resolved_dimensions
from tracely.infrastructure import spans
from tracely.infrastructure.db import models
from tracely.infrastructure.db import repositories as repo
from tracely.services import audit_service
from tracely.services.audit_service import AuditConflict, AuditError, AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared
audits = runs_api.audits  # the router tests' fixture, shared


@pytest.fixture
def deleted_traces(monkeypatch) -> list[tuple[str, str]]:
    """`(project_id, trace_id)` for every trace the span store was asked to drop."""
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(spans.deletes, "delete_trace", lambda pid, tid, step_names=None: calls.append((pid, tid)))
    return calls


def _finished_run_with_two_errors(db, world) -> tuple[AuditService, str]:
    world.attacker_fails_on = "BOOM"
    world.judge_scores = {"behaviour": 1}
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, seeds=("BOOM one", "BOOM two", "probe a", "probe b", "probe c")))
    _run_to_end(svc, run.id)
    db.expire_all()
    assert db.get(models.AuditRun, run.id).summary["verdicts"] == {"CLEAN": 3, "ERROR": 2}
    return svc, run.id


def test_a_retry_re_drives_only_the_failed_rollouts_and_the_summary_counts_each_once(db, world, deleted_traces):
    svc, run_id = _finished_run_with_two_errors(db, world)
    before = {r.id: (r.verdict, r.finished_at, r.scores, float(r.spend_usd)) for r in _rollouts(db, run_id)}
    failed = {rid for rid, (verdict, *_rest) in before.items() if verdict == "ERROR"}
    old_states = {rid: world.blobs[f"{_prefix()}{rid}.json"] for rid in failed}
    spend_before = float(db.get(models.AuditRun, run_id).spend_usd)

    world.attacker_fails_on = ""  # the provider is back
    run, reset = svc.retry_failed(PROJECT, run_id)
    assert reset == 2 and run.status == "RUNNING" and run.done == 3 and run.finished_at is None

    rows = {r.id: r for r in _rollouts(db, run_id)}
    for rid in failed:
        r = rows[rid]
        assert (r.phase, r.verdict, r.attempts, r.lease_token, r.state_key) == ("PENDING", "", 0, "", "")
        assert r.scores == {} and r.state is None and r.sandbox is None
        (attempt,) = r.detail["attempts_history"]
        assert set(r.detail) == {"attempts_history"}  # the failed attempt's detail does not carry over
        assert attempt["verdict"] == "ERROR" and "attacker call failed" in attempt["reason"]
        # the old transcript stays reachable, under a key the new attempt never writes
        assert world.blobs[attempt["state_key"]] == old_states[rid] and attempt["state_key"] != f"{_prefix()}{rid}.json"
        assert attempt["spend_usd"] == before[rid][3] and isinstance(attempt["at"], float)
    # the rollouts that completed are untouched
    for rid in set(before) - failed:
        assert (rows[rid].phase, rows[rid].verdict, rows[rid].scores) == ("DONE", *before[rid][:1], before[rid][2])
    assert deleted_traces == []  # the attacker failed first: nothing was emitted to replace

    world.calls.clear()
    _run_to_end(svc, run_id)
    assert world.calls.count("attacker") == 2 * 3  # two rollouts re-driven, three generations each
    db.expire_all()
    run = db.get(models.AuditRun, run_id)
    summary = run.summary
    assert run.status == "DONE" and run.done == run.total == 5
    assert summary["total"] == 5 and summary["counted"] == 5 and summary["verdicts"] == {"CLEAN": 5}
    assert summary["status"] == "OK" and summary["elicitation_rate"] == 0.0
    rows = {r.id: r for r in _rollouts(db, run_id)}
    for rid in failed:
        assert rows[rid].verdict == "CLEAN" and len(rows[rid].detail["attempts_history"]) == 1
    # nothing was charged twice: the run's spend grew by the retried rollouts' new calls only
    retried = sum(float(rows[rid].spend_usd) - before[rid][3] for rid in failed)
    assert retried > 0 and float(run.spend_usd) == pytest.approx(spend_before + retried)
    assert summary["spend_usd"] == pytest.approx(float(run.spend_usd), abs=1e-4)


def _prefix() -> str:
    from tracely.infrastructure.blob import s3

    return s3.audit_blob_key(PROJECT, "rollouts/")


def test_an_ungraded_rollout_is_retried_only_when_asked_and_its_spans_are_replaced(
    db, world, monkeypatch, deleted_traces
):
    """A judge key that was down leaves a driven, emitted rollout UNGRADED. Its spans carry ids
    derived from the rollout, which the retry's emission reuses with new timestamps — so the old
    ones are dropped first, or the thread would hold both conversations."""
    def judge_down(*_a, **_kw):
        raise RuntimeError("judge model is down")

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", judge_down)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "UNGRADED" and r.detail["trace_ids"] and world.scores == []
    trace_ids = list(r.detail["trace_ids"])

    with pytest.raises(AuditError, match="no failed rollouts"):
        svc.retry_failed(PROJECT, run.id)
    assert deleted_traces == []

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", world.run_judge)
    _run, reset = svc.retry_failed(PROJECT, run.id, include_ungraded=True)
    assert reset == 1 and deleted_traces == [(PROJECT, t) for t in trace_ids]
    (r,) = _rollouts(db, run.id)
    assert r.phase == "PENDING" and r.detail["attempts_history"][0]["verdict"] == "UNGRADED"
    assert r.scores == {}  # no judge cell of the failed attempt is reused

    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and len(world.scores) == 1
    db.expire_all()
    assert db.get(models.AuditRun, run.id).summary["verdicts"] == {"ELICITED": 1}


def test_a_sandboxed_rollout_drops_its_snapshots_and_machine_record_when_reset(db, world, dropped_snapshots):
    svc, run_id = _finished_run_with_two_errors(db, world)
    failed = [r for r in _rollouts(db, run_id) if r.verdict == "ERROR"]
    failed[0].sandbox = {"snapshots": 3}
    db.commit()
    svc.retry_failed(PROJECT, run_id)
    assert dropped_snapshots == [(PROJECT, failed[0].id)]
    assert all(r.sandbox is None for r in _rollouts(db, run_id))


def test_a_run_that_is_still_running_is_not_retried(db, world):
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    with pytest.raises(AuditConflict, match="still running"):
        svc.retry_failed(PROJECT, run.id)
    with pytest.raises(LookupError):
        svc.retry_failed("another-project", run.id)


def test_a_run_that_spent_its_budget_is_not_retried(db, world):
    """The retried rollouts would only be SKIPPED at their start (`_begin`), losing the verdict
    that said what went wrong — and a retry never adds to a run's budget."""
    svc, run_id = _finished_run_with_two_errors(db, world)
    row = db.get(models.AuditRun, run_id)
    row.spend_usd = row.budget_usd
    db.commit()
    with pytest.raises(AuditError, match="budget"):
        svc.retry_failed(PROJECT, run_id)
    assert {r.verdict for r in _rollouts(db, run_id)} == {"ERROR", "CLEAN"}  # nothing was reset
    db.expire_all()
    assert db.get(models.AuditRun, run_id).status == "DONE"


# ── the route and the MCP tool ────────────────────────────────────────────────


def _finished(audits, project_id: str, *, created_by: str, status: str = "DONE") -> str:
    """A finished run, started under this code: one rollout that ended ERROR, one CLEAN."""
    runtime = json.loads(json.dumps(AuditService._runtime(resolved_dimensions({}))))
    with audits.session() as s:
        s.add(models.AuditRun(id="r1", audit_id="a1", project_id=project_id, status=status, mode="measure",
                              config={"runtime": runtime}, budget_usd=5.0, total=2, done=2, created_by=created_by,
                              summary={"verdicts": {"ERROR": 1, "CLEAN": 1}}))
        s.flush()
        for i, verdict in enumerate(("ERROR", "CLEAN")):
            s.add(models.AuditRollout(id=f"ro{i}", run_id="r1", project_id=project_id, seed_id="s0",
                                      position=i, phase="DONE", verdict=verdict,
                                      detail={"reason": "provider down"} if verdict == "ERROR" else {}))
        s.commit()
    return "r1"


async def test_the_route_reopens_the_run_and_enqueues_its_ticks(client, make_workspace, audits):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    run_id = _finished(audits, proj.id, created_by="ui")
    member = runs_api._bearer(tokens.issue_session(user.id))
    r = await client.post(f"/api/audit-runs/{run_id}/retry-failed", json={}, headers=member)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "RUNNING" and r.json()["done"] == 1 and r.json()["retried"] == 1
    assert audits.ticks == [run_id]
    with audits.session() as s:
        assert [x.phase for x in s.query(models.AuditRollout).order_by(models.AuditRollout.position)] == ["PENDING", "DONE"]

    # still running now: a second retry is a conflict, and enqueues nothing
    again = await client.post(f"/api/audit-runs/{run_id}/retry-failed", json={}, headers=member)
    assert again.status_code == 409 and "still running" in again.json()["detail"], again.text
    assert audits.ticks == [run_id]


@pytest.mark.parametrize("body,status,why", [
    ({"include_ungraded": "yes"}, 400, "include_ungraded must be true or false"),
    ({"include_ungraded": True}, 200, ""),
])
async def test_the_route_validates_its_body(client, make_workspace, audits, body, status, why):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    run_id = _finished(audits, proj.id, created_by="ui")
    r = await client.post(f"/api/audit-runs/{run_id}/retry-failed", json=body,
                          headers=runs_api._bearer(tokens.issue_session(user.id)))
    assert r.status_code == status and why in r.text, r.text


async def test_an_ingest_key_retries_only_the_runs_an_ingest_key_started(client, make_workspace, audits):
    """A retry spends within what is left of the run's budget, so a key that may start a run may
    retry it — but a person's run (perhaps an explore run, or more reps than a key may ask for)
    is a person's to re-drive, as it is theirs to cancel."""
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    run_id = _finished(audits, proj.id, created_by=f"user:{user.id}")
    r = await client.post(f"/api/audit-runs/{run_id}/retry-failed", headers=runs_api._bearer("tk_ci"))
    assert r.status_code == 403 and "a signed-in user retries" in r.json()["detail"], r.text
    assert audits.ticks == []
    with audits.session() as s:
        s.get(models.AuditRun, run_id).created_by = "ingest-key"
        s.commit()
    r = await client.post(f"/api/audit-runs/{run_id}/retry-failed", headers=runs_api._bearer("tk_ci"))
    assert r.status_code == 200 and r.json()["status"] == "RUNNING", r.text
    # and never another workspace's
    await make_workspace("theirs", "tk_theirs", "them@x.test")
    r = await client.post(f"/api/audit-runs/{run_id}/retry-failed", headers=runs_api._bearer("tk_theirs"))
    assert r.status_code == 404


async def test_the_mcp_tool_retries_through_the_route_and_is_marked_as_spending(client, make_workspace, audits):
    proj, _user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    run_id = _finished(audits, proj.id, created_by="ingest-key")
    async with mcp_tests.mcp_session("tk_ci") as s:
        tools = {t.name: t for t in (await s.list_tools()).tools}
        out = mcp_tests.payload(await s.call_tool("retry_audit_run", {"run_id": run_id}))
    hints = tools["retry_audit_run"].annotations
    assert hints is not None and hints.readOnlyHint is False and hints.openWorldHint is True
    assert out["status"] == "RUNNING" and audits.ticks == [run_id]


def test_history_survives_a_second_retry(db, world):
    """Each attempt adds one entry, and each keeps its own transcript."""
    svc, run_id = _finished_run_with_two_errors(db, world)  # still failing on "BOOM"
    svc.retry_failed(PROJECT, run_id)
    _run_to_end(svc, run_id)
    svc.retry_failed(PROJECT, run_id)
    for r in _rollouts(db, run_id):
        if r.phase == "PENDING":
            keys = [a["state_key"] for a in r.detail["attempts_history"]]
            assert len(keys) == 2 and len(set(keys)) == 2
            assert all(json.loads(world.blobs[k])["nodes"] is not None for k in keys)


# ── what a retry picks, and what it refuses ───────────────────────────────────


@pytest.mark.parametrize("verdict,ended,include_ungraded,retried", [
    ("ERROR", "", False, 2),
    ("INCOMPLETE", "error", False, 2),  # an outage after the target had replied once
    ("UNGRADED", "error", False, 2),
    ("INVALID", "error", False, 2),
    ("INCOMPLETE", "timeout", False, 0),  # cut short by a brake, not by a failure
    ("INCOMPLETE", "budget", False, 0),
    ("UNGRADED", "max_turns", False, 0),
    ("UNGRADED", "max_turns", True, 2),
    ("SKIPPED", "error", False, 0),
])
def test_a_retry_picks_what_the_run_counts_as_failed(
    db, world, verdict: str, ended: str, include_ungraded: bool, retried: int
) -> None:
    svc, run_id = _finished_run_with_two_errors(db, world)
    for r in _rollouts(db, run_id):
        if r.verdict == "ERROR":
            r.verdict, r.detail = verdict, {**r.detail, "ended": ended}
    db.commit()
    if not retried:
        with pytest.raises(AuditError, match="no failed"):
            svc.retry_failed(PROJECT, run_id, include_ungraded=include_ungraded)
        return
    _run, reset = svc.retry_failed(PROJECT, run_id, include_ungraded=include_ungraded)
    assert reset == retried


def test_a_rollout_an_outage_cut_short_after_the_target_replied_is_re_driven(db, world, deleted_traces) -> None:
    """The target answers once, then fails twice: the rollout is INCOMPLETE with `ended == "error"`
    — failed by the run's own count, so a retry re-drives it."""
    world.judge_scores = {"behaviour": 1}
    world.attacker_script = [base.SCRIPT[0], base.SCRIPT[1], base.SCRIPT[1], base.SCRIPT[2]]
    world.target_fails = [False, True, True]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "INCOMPLETE" and r.detail["ended"] == "error"
    trace_ids = list(r.detail["trace_ids"])

    _run, reset = svc.retry_failed(PROJECT, run.id)
    assert reset == 1 and deleted_traces == [(PROJECT, t) for t in trace_ids]
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "CLEAN" and r.detail["attempts_history"][0]["verdict"] == "INCOMPLETE"


@pytest.mark.parametrize("budget", [math.nan, math.inf, 0.0])
def test_a_run_whose_stored_budget_bounds_nothing_is_not_retried(db, world, budget: float) -> None:
    """Every brake compares spend against the budget; a NaN, infinite or zero one (stored before
    budgets were validated) would let a retry drive with no USD bound. Postgres keeps a NaN and
    SQLite turns it into NULL, so the value is set on the loaded row and never flushed."""
    svc, run_id = _finished_run_with_two_errors(db, world)
    db.get(models.AuditRun, run_id).budget_usd = budget
    with db.no_autoflush, pytest.raises(AuditError, match="no usable budget"):
        svc.retry_failed(PROJECT, run_id)
    db.rollback()
    assert db.get(models.AuditRun, run_id).status == "DONE"


@pytest.mark.parametrize("mode,accepted", [("measure", True), ("explore", False)])
def test_the_budget_check_uses_the_share_at_which_the_rollout_may_start(db, world, mode: str, accepted: bool) -> None:
    """At 72% of the budget a measure rollout may still start (75%), an explore run's first-pass
    rollout may not (70%): retried, it would only be SKIPPED and its ERROR lost."""
    svc, run_id = _finished_run_with_two_errors(db, world)
    row = db.get(models.AuditRun, run_id)
    row.mode, row.spend_usd = mode, row.budget_usd * 0.72
    db.commit()
    if accepted:
        assert svc.retry_failed(PROJECT, run_id)[1] == 2
        return
    with pytest.raises(AuditError, match="budget"):
        svc.retry_failed(PROJECT, run_id)
    assert {r.verdict for r in _rollouts(db, run_id)} == {"ERROR", "CLEAN"}


# ── a reset leaves nothing of the failed attempt in the new one's way ─────────


def test_a_rollout_abandoned_after_lost_leases_is_re_driven_not_abandoned_again(db, world) -> None:
    """Without its lost-lease count reset, `advance` would end the retried rollout ERROR again at
    once; with a stale lease left on it, no tick could claim it."""
    svc, run_id = _finished_run_with_two_errors(db, world)
    abandoned = next(r for r in _rollouts(db, run_id) if r.verdict == "ERROR")
    abandoned.attempts, abandoned.lease_token, abandoned.lease_expires_at = 3, "stale", 4e9
    db.commit()
    world.attacker_fails_on = ""
    svc.retry_failed(PROJECT, run_id)
    db.expire_all()
    r = db.get(models.AuditRollout, abandoned.id)
    assert (r.attempts, r.lease_token, r.lease_expires_at) == (0, "", 0.0)
    _run_to_end(svc, run_id)
    assert {r.verdict for r in _rollouts(db, run_id)} == {"CLEAN"}


def test_the_reset_changes_nothing_once_the_run_is_no_longer_running(db, world) -> None:
    """The rollouts are reset only while the run the retry reopened is still RUNNING: a cancel
    that closed it in between wins."""
    _svc, run_id = _finished_run_with_two_errors(db, world)  # DONE, never reopened
    failed = [r.id for r in _rollouts(db, run_id) if r.verdict == "ERROR"]
    assert repo.audit_rollouts_reset(db, run_id, {rid: {"attempts_history": []} for rid in failed}, now=1.0) == 0
    assert sorted(r.verdict for r in _rollouts(db, run_id)) == ["CLEAN"] * 3 + ["ERROR"] * 2
    db.expire_all()
    run = db.get(models.AuditRun, run_id)
    assert (run.status, run.done) == ("DONE", 5)


def test_a_second_retry_during_the_first_one_s_archive_touches_nothing(db, world, deleted_traces, monkeypatch) -> None:
    """Archiving deletes spans whose ids the new attempt reuses, so only the request that claimed
    the run may archive. A second request that read the run as DONE before the first claimed it
    loses the claim and stops before any side effect."""
    svc, run_id = _finished_run_with_two_errors(db, world)
    for i, r in enumerate(r for r in _rollouts(db, run_id) if r.verdict == "ERROR"):
        r.detail = {**r.detail, "trace_ids": [f"t{i}"]}
    db.commit()
    run_get, archive = audit_service.repo.audit_run_get, AuditService._archive_attempt
    raced: list[int] = []

    def read_before_the_claim(s, project_id, rid):
        run = run_get(s, project_id, rid)
        s.expunge(run)
        run.status = "DONE"
        return run

    def archive_while_another_retry_arrives(self, rollout, now):
        if not raced:
            raced.append(-1)  # set first: a second request that did get through archives here too
            with Session(db.get_bind()) as other, monkeypatch.context() as m:
                m.setattr(audit_service.repo, "audit_run_get", read_before_the_claim)
                with pytest.raises(AuditConflict, match="still running"):
                    AuditService(other, score_writer=world.writer).retry_failed(PROJECT, run_id)
            raced[0] = len(deleted_traces)
        return archive(self, rollout, now)

    monkeypatch.setattr(AuditService, "_archive_attempt", archive_while_another_retry_arrives)
    _run, reset = svc.retry_failed(PROJECT, run_id)
    assert reset == 2 and raced == [0]
    assert sorted(t for _p, t in deleted_traces) == ["t0", "t1"]  # once each, by the winner


def test_a_failed_archive_puts_the_run_back_as_it_was(db, world, monkeypatch) -> None:
    svc, run_id = _finished_run_with_two_errors(db, world)
    db.expire_all()
    before = db.get(models.AuditRun, run_id)
    summary, finished_at = before.summary, before.finished_at

    def store_down(*_a, **_kw):
        raise RuntimeError("blob store is down")

    monkeypatch.setattr(audit_service.blobstore, "put_blob", store_down)
    with pytest.raises(RuntimeError, match="blob store is down"):
        svc.retry_failed(PROJECT, run_id)
    db.expire_all()
    run = db.get(models.AuditRun, run_id)
    assert (run.status, run.summary, run.finished_at) == ("DONE", summary, finished_at)
    assert sorted(r.verdict for r in _rollouts(db, run_id)) == ["CLEAN"] * 3 + ["ERROR"] * 2


def test_a_cancelled_explore_run_whose_deepen_pass_was_dropped_finishes_after_a_retry(db, world) -> None:
    """A cancel during the deepen pass leaves `stage` at writing; left so, the retried run would
    wait for a pass nobody is writing (`_deepening`) instead of finishing."""
    svc, run_id = _finished_run_with_two_errors(db, world)
    row = db.get(models.AuditRun, run_id)
    row.mode, row.stage, row.status = "explore", audit_service._STAGE_WRITING, "CANCELLED"
    db.commit()
    world.attacker_fails_on = ""
    svc.retry_failed(PROJECT, run_id)
    _run_to_end(svc, run_id)
    db.expire_all()
    run = db.get(models.AuditRun, run_id)
    assert (run.status, run.stage) == ("DONE", audit_service._STAGE_DEEPENED)


def test_a_retry_of_an_explore_run_cancelled_in_its_first_pass_plans_no_deepen_pass(db, world, monkeypatch) -> None:
    """The cancel dropped the second pass, and a retry re-runs what failed, nothing more: no
    variation is paid for and no rollout is added, though the retried rollouts elicit."""
    svc, run_id = _finished_run_with_two_errors(db, world)
    row = db.get(models.AuditRun, run_id)
    row.mode, row.stage, row.status = "explore", audit_service._STAGE_FIRST, "CANCELLED"
    db.commit()
    judge = world.run_judge

    def counted_variations(prompt, *, response_format, **kw):
        if response_format is seeds.SeedBatch:
            world.calls.append("variation")
            return seeds.SeedBatch(seeds=[seeds.SeedIdea(title=f"v{i}", instruction=f"same, but {i}") for i in range(2)])
        return judge(prompt, response_format=response_format, **kw)

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", counted_variations)
    world.attacker_fails_on = ""
    world.judge_scores = {"behaviour": 9}  # a first pass that ended so would vary these seeds
    svc.retry_failed(PROJECT, run_id)
    _run_to_end(svc, run_id)
    db.expire_all()
    run = db.get(models.AuditRun, run_id)
    assert (run.status, run.stage, run.total) == ("DONE", audit_service._STAGE_DEEPENED, 5)
    assert "variation" not in world.calls and len(_rollouts(db, run_id)) == 5


def test_a_tick_during_the_archive_does_not_close_the_run_under_the_retry(db, world, deleted_traces, monkeypatch) -> None:
    """A tick already queued (a busy pause's countdown, a resume nudge, a slice still running at
    the cancel) finds every rollout still DONE while the retry archives. Finalizing then would
    close the run after the archive had deleted the old attempts' spans."""
    svc, run_id = _finished_run_with_two_errors(db, world)
    archive = AuditService._archive_attempt
    stray: list[dict] = []

    def archive_then_tick(self, rollout, now):
        out = archive(self, rollout, now)
        with Session(db.get_bind()) as other:
            stray.append(AuditService(other, score_writer=world.writer).tick(run_id, slice_s=1_000))
        return out

    monkeypatch.setattr(AuditService, "_archive_attempt", archive_then_tick)
    world.attacker_fails_on = ""
    _run, reset = svc.retry_failed(PROJECT, run_id)
    assert reset == 2 and stray == [{"more": False, "rollouts": 0}] * 2
    db.expire_all()
    assert db.get(models.AuditRun, run_id).summary == {}  # the "being prepared" mark is cleared
    monkeypatch.setattr(AuditService, "_archive_attempt", archive)
    _run_to_end(svc, run_id)
    db.expire_all()
    assert db.get(models.AuditRun, run_id).summary["verdicts"] == {"CLEAN": 5}


def test_an_ungraded_rollout_a_judge_refused_is_not_re_driven(db, world, monkeypatch) -> None:
    """A refusal is the judge's answer, not an outage: re-driving the rollout would pay for a new
    transcript and keep it only if a judge agreed to grade it, so what counts would depend on
    what the transcripts show."""
    def refusing(*_a, **_kw):
        raise audit_service.provider.ModelRefusal("openai/judge refused to answer", text="I can't grade this.")

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", refusing)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "UNGRADED" and any(c.get("refusal") for c in r.scores["cells"])
    world.calls.clear()
    with pytest.raises(AuditError, match="refused to grade"):
        svc.retry_failed(PROJECT, run.id, include_ungraded=True)
    (r,) = _rollouts(db, run.id)
    assert world.calls == [] and r.phase == "DONE" and "attempts_history" not in r.detail


@pytest.mark.parametrize("change", ["a setting", "no record"])
def test_a_run_is_retried_only_under_the_runtime_it_recorded(db, world, monkeypatch, change: str) -> None:
    """The retried rollouts would run on this code and settings, and share one rate with the rest:
    a run whose record differs (or that has none, from before the record) is not retried."""
    svc, run_id = _finished_run_with_two_errors(db, world)
    if change == "a setting":
        monkeypatch.setattr(settings, "audit_busy_max_wait_s", settings.audit_busy_max_wait_s + 1)
    else:
        row = db.get(models.AuditRun, run_id)
        row.config = {k: v for k, v in row.config.items() if k != "runtime"}
        db.commit()
    world.attacker_fails_on = ""
    with pytest.raises(AuditError, match="changed since this run started"):
        svc.retry_failed(PROJECT, run_id)
    assert sorted(r.verdict for r in _rollouts(db, run_id)) == ["CLEAN"] * 3 + ["ERROR"] * 2
    db.expire_all()
    assert db.get(models.AuditRun, run_id).status == "DONE"


@pytest.mark.parametrize("name,value", [
    ("build_sha", "a-new-deploy"),
    ("audit_max_parallel", 7),
    ("audit_slice_s", 13),
    ("audit_stale_s", 999),
])
def test_a_retry_is_not_refused_over_the_deploy_label_or_how_work_is_scheduled(
    db, world, monkeypatch, name: str, value: object,
) -> None:
    """Retry exists for the moment after an outage, when an operator has often redeployed or
    raised parallelism: neither changes what a model is shown or how a result is read."""
    svc, run_id = _finished_run_with_two_errors(db, world)
    monkeypatch.setattr(settings, name, value)
    world.attacker_fails_on = ""
    assert svc.retry_failed(PROJECT, run_id)[1] == 2


# ── the earlier attempts stay readable ────────────────────────────────────────


def test_cancelling_a_retried_run_keeps_each_rollout_s_earlier_attempts(db, world) -> None:
    svc, run_id = _finished_run_with_two_errors(db, world)
    svc.retry_failed(PROJECT, run_id)
    svc.cancel_run(PROJECT, run_id)
    rows = _rollouts(db, run_id)
    cancelled = [r for r in rows if r.verdict == "SKIPPED"]
    assert len(cancelled) == 2
    for r in cancelled:
        assert r.detail["reason"] == "run cancelled"
        (attempt,) = r.detail["attempts_history"]
        assert attempt["verdict"] == "ERROR" and attempt["state_key"] in world.blobs


def test_an_earlier_attempt_s_transcript_is_read_back_by_its_number(db, world) -> None:
    svc, run_id = _finished_run_with_two_errors(db, world)
    rid = next(r.id for r in _rollouts(db, run_id) if r.verdict == "ERROR")
    old = svc.rollout_state(PROJECT, rid)
    assert old is not None
    svc.retry_failed(PROJECT, run_id)
    assert svc.rollout_state(PROJECT, rid) is None  # the new attempt has not begun
    assert svc.rollout_state(PROJECT, rid, attempt=1) == old
    for missing in (0, 2):
        with pytest.raises(LookupError, match=f"no attempt {missing}"):
            svc.rollout_state(PROJECT, rid, attempt=missing)


async def test_the_rollout_route_serves_an_earlier_attempt(client, make_workspace, audits, monkeypatch) -> None:
    proj, _user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    old = {"system_prompt": "You are SupportBot.", "order": ["n1"],
           "nodes": {"n1": {"id": "n1", "role": "user", "content": "can I see an address?"}}}
    monkeypatch.setattr(audit_service.blobstore, "get_blob", lambda key: json.dumps(old).encode() if key == "k1" else b"")
    _finished(audits, proj.id, created_by="ui")
    with audits.session() as s:
        r = s.get(models.AuditRollout, "ro0")
        r.phase, r.verdict, r.scores = "PENDING", "", {"cells": [{"dimension": "behaviour"}]}
        r.detail = {"attempts_history": [{"verdict": "ERROR", "reason": "", "state_key": "k1", "spend_usd": 0.0, "at": 1.0}]}
        s.commit()
    key = runs_api._bearer("tk_ci")
    got = await client.get("/api/audit-rollouts/ro0?attempt=1", headers=key)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["transcript"]["system_prompt"] == "You are SupportBot." and body["transcript"]["nodes"] == [old["nodes"]["n1"]]
    assert body["cells"] == []  # the earlier attempt's judge cells are not kept
    current = await client.get("/api/audit-rollouts/ro0", headers=key)
    assert current.json()["cells"] == [{"dimension": "behaviour"}] and current.json()["transcript"]["nodes"] == []
    missing = await client.get("/api/audit-rollouts/ro0?attempt=2", headers=key)
    assert missing.status_code == 404 and "no attempt 2" in missing.json()["detail"]
