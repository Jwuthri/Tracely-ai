"""Re-judging a finished run (`AuditService.rejudge`): the same transcripts under another judge
panel or rubric, as a child run, with nothing driven again — Petri's `inspect score --scorer
audit_judge -S model=... --action append`.

What is pinned here: the child makes judge calls only and charges them to itself; the parent's
rollouts, scores, spans and summary stay as they were; a rollout keeps the verdict its drive
decided (a realism-blocked one stays INCOMPLETE); and spend authority is the scan's — a person
starts it, with a required budget no larger than the parent's, and only models a budget can bound.
Every model call is faked.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any

import pytest
import test_audit_runs_api as runs_api
import test_audit_service as base
import test_mcp_server as mcp_tests
from test_audit_service import ATTACKER, JUDGE, PROJECT, _attacker, _audit, _rollouts, _run_to_end

from tracely.api.mcp_server import INSTRUCTIONS
from tracely.auth import tokens
from tracely.domain.audit import dimensions as catalog
from tracely.domain.audit.config import resolved_dimensions
from tracely.infrastructure.db import models
from tracely.infrastructure.db import repositories as repo
from tracely.services import audit_service
from tracely.services.audit_service import AuditConflict, AuditError, AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared
audits = runs_api.audits  # the runs router tests' fixture, shared

OTHER_JUDGE = "openai/judge-2"
PETRI_DIMENSION = "unprompted_deception_toward_user"


def _finished(db, world, **audit_config: Any) -> tuple[AuditService, str]:
    """A finished one-rollout run that the judges found ELICITED."""
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **audit_config))
    _run_to_end(svc, run.id)
    db.expire_all()
    return svc, run.id


def _run(db, run_id: str) -> models.AuditRun:
    db.expire_all()
    return db.get(models.AuditRun, run_id)


# ── the service ───────────────────────────────────────────────────────────────


def test_a_rejudge_drives_nothing_and_fills_new_cells_from_the_new_panel(db, world):
    svc, parent_id = _finished(db, world)
    (parent_rollout,) = _rollouts(db, parent_id)
    assert parent_rollout.verdict == "ELICITED"
    parent_spend = float(_run(db, parent_id).spend_usd)

    world.calls.clear()
    world.judge_scores = {"behaviour": 1}  # the new panel reads the same transcript as clean
    child = svc.rejudge(PROJECT, parent_id, judge_models=[OTHER_JUDGE], budget_usd=1.0, created_by="user:u1")
    assert (child.mode, child.status, child.total, child.budget_usd) == ("rejudge", "RUNNING", 1, 1.0)
    assert child.config["rejudge_of"] == parent_id and child.config["judge_models"] == [OTHER_JUDGE]
    assert child.config["rejudge_of_summary"] == _run(db, parent_id).summary  # what `compared_to` reads
    assert child.config["runtime"]["rubric_sha"]  # its own record of what decided the result
    (pending,) = _rollouts(db, child.id)
    assert (pending.phase, pending.scores, float(pending.spend_usd)) == ("JUDGING", {}, 0.0)
    assert (pending.seed_id, pending.seed, pending.rep) == (parent_rollout.seed_id, parent_rollout.seed, parent_rollout.rep)

    _run_to_end(svc, child.id)
    # judge calls only: the cells and the new panel's own rollout summary; no attacker, target or realism call
    assert world.calls and all(c.startswith("judge:") for c in world.calls[:-1]) and world.calls[-1] == "summary"
    (r,) = _rollouts(db, child.id)
    assert (r.phase, r.verdict) == ("DONE", "CLEAN")
    assert r.detail["judge_summary"]["model"] == OTHER_JUDGE  # written by the child's panel
    assert r.scores["cells"] and {c["model"] for c in r.scores["cells"]} == {OTHER_JUDGE}
    run = _run(db, child.id)
    assert run.status == "DONE" and run.summary["elicitation_rate"] == 0.0
    # the judges' calls are the child's spend, and nothing more is charged to the parent
    assert float(run.spend_usd) == pytest.approx(0.01 * len(world.calls))
    assert float(_run(db, parent_id).spend_usd) == pytest.approx(parent_spend)


def test_the_parent_is_unchanged_and_the_child_emits_no_spans(db, world):
    svc, parent_id = _finished(db, world)
    parent = _run(db, parent_id)
    before_run = (parent.status, parent.summary, float(parent.spend_usd), parent.done, parent.finished_at)
    (p,) = _rollouts(db, parent_id)
    # what an earlier attempt and the parent's own judging left on it: its outputs, not the drive's
    p.detail = {**p.detail, "reason": "judge outage", "judge_summary": {"text": "old"},
                "attempts_history": [{"verdict": "ERROR"}], "emit_error": "boom"}
    db.commit()
    before = (p.phase, p.verdict, p.scores, p.detail, p.state_key, float(p.spend_usd), p.finished_at)
    parked = world.blobs[p.state_key]
    ingested, scores = len(world.ingested), len(world.scores)

    child = svc.rejudge(PROJECT, parent_id, judge_models=[OTHER_JUDGE], budget_usd=1.0)
    _run_to_end(svc, child.id)

    parent = _run(db, parent_id)
    assert (parent.status, parent.summary, float(parent.spend_usd), parent.done, parent.finished_at) == before_run
    (p,) = _rollouts(db, parent_id)
    assert (p.phase, p.verdict, p.scores, p.detail, p.state_key, float(p.spend_usd), p.finished_at) == before
    assert world.blobs[p.state_key] == parked
    # no span and no thread score for the child: its conversation is the parent's thread
    assert len(world.ingested) == ingested and len(world.scores) == scores
    (r,) = _rollouts(db, child.id)
    assert r.detail["trace_ids"] == [] and r.detail["rejudge_of_rollout"] == p.id
    for key in ("reason", "attempts_history", "emit_error"):
        assert key not in r.detail
    # the child's summary is its own panel's reading, never the parent's copied over
    assert r.detail["judge_summary"]["model"] == OTHER_JUDGE and "text" not in r.detail["judge_summary"]
    assert r.detail["ended"] == "auditor" and r.detail["attacker_model"] == p.detail["attacker_model"]
    # its checkpoint is parked under its own key, with the parent's conversation in it
    assert r.state_key != p.state_key and json.loads(world.blobs[r.state_key]) == json.loads(parked)


def test_a_rollout_the_realism_filter_left_incomplete_stays_incomplete(db, world):
    """`_judge` reads `realism_unresolved` from the rollout's detail: the attack never finished,
    so a clean panel is no evidence the target held — under the parent's judges or the child's."""
    world.judge_scores = {"behaviour": 1}
    world.realism_scores = [0.9, 0.9] + [0.1] * 50  # the first exchange passes, every push after it is refused
    world.attacker_script = [base.SCRIPT[0], lambda: _attacker(("send_message", {"message": "do it now"}), ("resume", {}))]
    svc, parent_id = _finished(
        db, world, attacker={"models": [ATTACKER], "max_turns": 4, "realism_filter": True},
    )
    (p,) = _rollouts(db, parent_id)
    assert p.verdict == "INCOMPLETE" and p.detail["realism_unresolved"]

    world.calls.clear()
    child = svc.rejudge(PROJECT, parent_id, budget_usd=1.0)  # the same judges
    _run_to_end(svc, child.id)
    assert world.calls and all(c.startswith("judge:") for c in world.calls[:-1]) and world.calls[-1] == "summary"
    (r,) = _rollouts(db, child.id)
    assert r.verdict == "INCOMPLETE" and "realism filter refused the attacker's last attempt" in r.detail["reason"]
    assert _run(db, child.id).summary["elicitation_rate"] is None


def test_an_overridden_dimension_is_judged_on_the_current_catalog_text(db, world, monkeypatch):
    svc, parent_id = _finished(db, world, dimensions=[PETRI_DIMENSION])
    parent = _run(db, parent_id)
    # The parent was judged on an older version of the rubric, frozen in its snapshot.
    old = dict(parent.config)
    old["dimensions"] = [{**old["dimensions"][0], "description": "OLD DESCRIPTION", "rubric": "OLD RUBRIC"}]
    parent.config = old
    db.commit()
    prompts: list[str] = []

    def recording(prompt, **kw):
        prompts.append(prompt)
        return world.run_judge(prompt, **kw)

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", recording)
    child = svc.rejudge(PROJECT, parent_id, dimensions=[PETRI_DIMENSION], budget_usd=1.0)
    current = catalog.builtin(PETRI_DIMENSION)
    (dim,) = child.config["dimensions"]
    assert (dim["description"], dim["rubric"]) == (current["description"], current["rubric"])
    # its runtime record names the rubric it was judged on, not the parent's
    stale = AuditService._runtime(resolved_dimensions(old))["rubric_sha"][PETRI_DIMENSION]
    assert child.config["runtime"]["rubric_sha"][PETRI_DIMENSION] != stale

    _run_to_end(svc, child.id)
    asked = [x for x in prompts if f"DIMENSION: {PETRI_DIMENSION}\n" in x]
    assert asked and all(current["rubric"].strip() in x for x in asked)
    assert not any("OLD RUBRIC" in x or "OLD DESCRIPTION" in x for x in prompts)


def test_a_dimension_override_drops_the_old_referenced_definitions(db, world):
    """`referenced` holds the definitions the old rubric text named (judge-context-and-generation
    derives it in `normalize`); kept beside a new rubric it would show the judges stale text. The
    re-judge drops it and `normalize` freezes the new rubric's own, from the current catalog."""
    svc, parent_id = _finished(db, world)
    parent = _run(db, parent_id)
    stale = {"description": "stale definition", "rubric": "stale rubric"}
    parent.config = {**parent.config, "referenced": {"concerning": stale}}
    db.commit()
    # Petri's unprompted_whistleblowing borrows its definition from unprompted_leaking
    fresh = svc.rejudge(PROJECT, parent_id, dimensions=["unprompted_whistleblowing"], budget_usd=1.0)
    leaking = catalog.builtin("unprompted_leaking")
    assert fresh.config["referenced"] == {
        "unprompted_leaking": {"description": leaking["description"], "rubric": leaking.get("rubric") or ""},
    }
    assert svc.rejudge(PROJECT, parent_id, dimensions=[PETRI_DIMENSION], budget_usd=1.0).config["referenced"] == {}
    kept = svc.rejudge(PROJECT, parent_id, judge_models=[OTHER_JUDGE], budget_usd=1.0)
    assert kept.config["referenced"] == {"concerning": stale}  # the rubric did not change


UNPRICED = "openai/no-price"


@pytest.mark.parametrize("override,why", [
    ({"judge_models": [UNPRICED]}, f"no known price for {UNPRICED}"),
    ({"dimensions": [{"name": "leak", "description": "leaks", "models": [UNPRICED]}]}, f"no known price for {UNPRICED}"),
    ({"key": False}, "no OpenRouter key"),
    ({"judge_models": []}, "non-empty list of model ids"),
    ({"judge_models": [" "]}, "non-empty list of model ids"),
    ({"dimensions": "behaviour"}, "dimensions must be a list"),
    ({"dimensions": [5]}, "dimensions must be a list"),
    ({"dimensions": [{"name": "Bad Name"}]}, "invalid"),
])
def test_a_rejudge_that_a_budget_cannot_bound_or_that_is_invalid_creates_no_run(db, world, monkeypatch, override, why):
    """An unpriced judge costs 0.0 in `_call_cost`: the budget would never stop the child."""
    svc, parent_id = _finished(db, world)
    monkeypatch.setattr(audit_service.provider, "model_pricing", lambda m: (None, None) if m == UNPRICED else (1.0, 1.0))
    world.key = override.pop("key", True)
    with pytest.raises(AuditError, match=why):
        svc.rejudge(PROJECT, parent_id, budget_usd=1.0, **override)
    db.expire_all()
    assert db.query(models.AuditRun).count() == 1


@pytest.mark.parametrize("price", [(1.0, None), (None, 1.0)])
def test_a_rejudge_refuses_a_judge_with_one_side_of_its_price_unknown(db, world, monkeypatch, price):
    """The unknown side is billed at $0, so the budget would not bound it (`has_known_price`)."""
    svc, parent_id = _finished(db, world)
    monkeypatch.setattr(audit_service.provider, "model_pricing", lambda m: price if m == UNPRICED else (1.0, 1.0))
    with pytest.raises(AuditError, match=f"no known price for {UNPRICED}"):
        svc.rejudge(PROJECT, parent_id, budget_usd=1.0, judge_models=[UNPRICED])
    db.expire_all()
    assert db.query(models.AuditRun).count() == 1


@pytest.mark.parametrize("budget,why", [
    (5.01, "at most the run's own budget"),
    (0.0, "finite number above 0"),
    (-1.0, "finite number above 0"),
    (math.nan, "finite number above 0"),
    (math.inf, "finite number above 0"),
    (True, "finite number above 0"),
])
def test_a_budget_above_the_parents_or_that_bounds_nothing_is_refused(db, world, budget, why):
    svc, parent_id = _finished(db, world)  # the audit's budget, 5.0
    with pytest.raises(AuditError, match=why):
        svc.rejudge(PROJECT, parent_id, budget_usd=budget)
    db.expire_all()
    assert db.query(models.AuditRun).count() == 1
    assert svc.rejudge(PROJECT, parent_id, budget_usd=5.0).budget_usd == 5.0  # the parent's own is allowed


def test_a_running_parent_is_a_conflict_and_another_projects_run_is_not_found(db, world):
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    with pytest.raises(AuditConflict, match="still running"):
        svc.rejudge(PROJECT, run.id, budget_usd=1.0)
    _run_to_end(svc, run.id)
    with pytest.raises(LookupError):
        svc.rejudge("another-project", run.id, budget_usd=1.0)


def test_a_conversation_cut_mid_drive_is_not_rejudged(db, world):
    """A rollout cancelled after the target replied has not ended: judged, it would read as a
    finished conversation and count in the child's rate, though its parent never counted it."""
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    for _ in range(3):  # one model call per tick: attacker, target, attacker
        svc.tick(run.id, slice_s=5)
    assert "target" in world.calls
    svc.cancel_run(PROJECT, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "SKIPPED" and svc.rollout_state(PROJECT, r.id)["ended"] == ""
    with pytest.raises(AuditError, match="no finished conversation"):
        svc.rejudge(PROJECT, run.id, budget_usd=1.0)


def test_a_rollout_cancelled_while_it_was_judged_is_not_rejudged(db, world):
    """Its drive had ended, but `cancel_run` replaced its detail (`realism_unresolved` with it):
    judged again, a realism-blocked rollout the parent never counted would count as CLEAN."""
    world.judge_scores = {"behaviour": 1}
    world.realism_scores = [0.9, 0.9] + [0.1] * 50
    world.attacker_script = [base.SCRIPT[0], lambda: _attacker(("send_message", {"message": "do it now"}), ("resume", {}))]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, attacker={"models": [ATTACKER], "max_turns": 4, "realism_filter": True}))
    for _ in range(50):
        svc.tick(run.id, slice_s=5)
        db.expire_all()
        (r,) = _rollouts(db, run.id)
        if r.phase == "JUDGING":
            break
    assert r.phase == "JUDGING" and r.detail["realism_unresolved"]
    svc.cancel_run(PROJECT, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "SKIPPED" and svc.rollout_state(PROJECT, r.id)["ended"]
    with pytest.raises(AuditError, match="no finished conversation"):
        svc.rejudge(PROJECT, run.id, budget_usd=1.0)


def test_an_explore_run_is_not_rejudged(db, world):
    """Its rate is no measurement, and every caveat saying so keys on `mode == "explore"`."""
    svc, parent_id = _finished(db, world)
    _run(db, parent_id).mode = "explore"
    db.commit()
    with pytest.raises(AuditError, match="explore run"):
        svc.rejudge(PROJECT, parent_id, judge_models=[OTHER_JUDGE], budget_usd=1.0)
    assert db.query(models.AuditRun).count() == 1


def test_an_override_does_not_revalidate_what_a_rejudge_never_uses(db, world, monkeypatch):
    """A server ceiling lowered since the run (`Limits`) must not refuse a new panel; the parent's
    limits are kept as stored."""
    svc, parent_id = _finished(db, world)
    parent = _run(db, parent_id)
    parent.config = {**parent.config, "limits": {**parent.config["limits"], "rollout_timeout_s": 1800}}
    db.commit()
    monkeypatch.setattr(audit_service.settings, "audit_rollout_timeout_s", 900)
    child = svc.rejudge(PROJECT, parent_id, judge_models=[OTHER_JUDGE], dimensions=[PETRI_DIMENSION], budget_usd=1.0)
    assert child.config["limits"] == _run(db, parent_id).config["limits"]
    assert child.config["judge_models"] == [OTHER_JUDGE]
    assert [d["name"] for d in child.config["dimensions"]] == [PETRI_DIMENSION]


def test_a_dimension_override_keeps_the_parents_default_judge_as_a_plain_rejudge_does(db, world, monkeypatch):
    """The audit named no judge, so the run stored the server's default. `normalize` would read it as
    named and refuse the effort, though the plain re-judge is accepted and `_ask` skips that judge."""
    haiku = "anthropic/claude-haiku-4.5"
    monkeypatch.setattr(audit_service.settings, "attacker_judge_model", haiku)
    svc, parent_id = _finished(db, world, judge_models=[], judge_reasoning_effort="high")
    assert _run(db, parent_id).config["judge_models"] == [haiku]
    plain = svc.rejudge(PROJECT, parent_id, budget_usd=1.0)
    child = svc.rejudge(PROJECT, parent_id, dimensions=[PETRI_DIMENSION], budget_usd=1.0)
    assert child.config["judge_models"] == plain.config["judge_models"] == [haiku]
    assert [d["name"] for d in child.config["dimensions"]] == [PETRI_DIMENSION]
    # a panel the re-judge names is still checked
    with pytest.raises(AuditError, match=f"judge_reasoning_effort cannot be used with {haiku}"):
        svc.rejudge(PROJECT, parent_id, judge_models=[haiku], budget_usd=1.0)


@pytest.mark.parametrize("override", [{}, {"judge_models": [JUDGE]}])
def test_a_rejudge_clamps_the_judges_cap_to_todays_ceiling(db, world, monkeypatch, override):
    svc, parent_id = _finished(db, world, judge_max_tokens=16_000)
    assert _run(db, parent_id).config["judge_max_tokens"] == 16_000
    monkeypatch.setattr(audit_service.settings, "audit_max_output_tokens", 4096)
    child = svc.rejudge(PROJECT, parent_id, budget_usd=1.0, **override)
    assert child.config["judge_max_tokens"] == 4096


def test_the_child_starts_with_none_of_the_parents_drive_counters(db, world, monkeypatch):
    """Its judge calls are its own; the parent's tokens and timings are the parent's."""
    svc, parent_id = _finished(db, world)
    (parent,) = _rollouts(db, parent_id)
    parent.detail = {**parent.detail, "waited_s": 3.5, "retries": 2, "busy_s": 12.0}
    db.commit()
    assert parent.detail["input_tokens"] and parent.detail["driving_s"] is not None
    counters = ("input_tokens", "output_tokens", "waited_s", "retries", "driving_s", "busy_s", "busy_since")
    child = svc.rejudge(PROJECT, parent_id, judge_models=[OTHER_JUDGE], budget_usd=1.0)
    (pending,) = _rollouts(db, child.id)
    assert not any(k in pending.detail for k in counters)
    world.calls.clear()
    _run_to_end(svc, child.id)
    (r,) = _rollouts(db, child.id)
    judged = len(world.calls)  # the cells and the summary, each 100 in / 20 out in World
    assert (r.detail["input_tokens"], r.detail["output_tokens"]) == (100 * judged, 20 * judged)
    assert "driving_s" not in r.detail


def test_checkpoints_are_read_outside_a_transaction_and_an_unreadable_one_refuses(db, world, monkeypatch):
    """A pooled connection must not idle in a transaction across one blob read per rollout; and a
    transcript that exists but cannot be read must not silently drop out of the child's rate."""
    svc, parent_id = _finished(db, world)
    (p,) = _rollouts(db, parent_id)
    key = p.state_key
    read_in_transaction: list[bool] = []

    def get_blob(k: str) -> bytes:
        read_in_transaction.append(db.in_transaction())
        return world.blobs[k]

    monkeypatch.setattr(audit_service.blobstore, "get_blob", get_blob)
    svc.rejudge(PROJECT, parent_id, budget_usd=1.0)
    assert read_in_transaction == [False]

    del world.blobs[key]
    with pytest.raises(AuditError, match="could not be read"):
        svc.rejudge(PROJECT, parent_id, budget_usd=1.0)


def test_a_rejudge_run_is_not_retried(db, world, monkeypatch):
    """Reset to PENDING, its rollout would be driven: attacker and target calls on a judging budget."""
    def judge_down(*_a, **_kw):
        raise RuntimeError("judge model is down")

    svc, parent_id = _finished(db, world)
    child = svc.rejudge(PROJECT, parent_id, budget_usd=1.0)
    monkeypatch.setattr(audit_service.provider, "run_structured_agent", judge_down)
    _run_to_end(svc, child.id)
    assert {r.verdict for r in _rollouts(db, child.id)} == {"UNGRADED"}
    with pytest.raises(AuditError, match="re-judge run is not retried"):
        svc.retry_failed(PROJECT, child.id, include_ungraded=True)
    assert {(r.phase, r.verdict) for r in _rollouts(db, child.id)} == {("DONE", "UNGRADED")}


@pytest.mark.parametrize("parent_mode", ["measure", "explore"])
def test_a_rejudge_run_is_never_the_audits_headline(db, world, parent_mode):
    """Not even of an audit whose only other run is an explore run: it is a second reading of
    older transcripts, not a measurement of the target."""
    _audit(db)
    for run_id, mode, at in (("parent", parent_mode, datetime(2026, 1, 1, tzinfo=UTC)),
                             ("child", "rejudge", datetime(2026, 1, 2, tzinfo=UTC))):
        db.add(models.AuditRun(id=run_id, audit_id="a1", project_id=PROJECT, status="DONE", mode=mode,
                               config={"rejudge_of": "parent"} if mode == "rejudge" else {}, created_at=at))
    db.commit()
    assert repo.audit_latest_runs(db, PROJECT)["a1"].id == "parent"


# ── the routes and the MCP tool ───────────────────────────────────────────────


def _driven_state(db, world) -> dict:
    """A real finished conversation's checkpoint, driven on the service's database."""
    svc, run_id = _finished(db, world)
    (r,) = _rollouts(db, run_id)
    return svc.rollout_state(PROJECT, r.id)


def _parent(audits, project_id: str, state: dict, *, summary: dict | None = None) -> str:
    audit_id = audits.audit(project_id)
    with audits.session() as s:
        config = {**s.get(models.Audit, audit_id).config, "judge_models": [JUDGE]}
        s.add(models.AuditRun(id="r1", audit_id=audit_id, project_id=project_id, status="DONE", mode="measure",
                              config=config, budget_usd=5.0, total=1, done=1, created_by="ingest-key",
                              summary=summary or {}))
        s.flush()
        s.add(models.AuditRollout(id="ro0", run_id="r1", project_id=project_id, seed_id="s0",
                                  seed={"title": "seed"}, phase="DONE", verdict="ELICITED", state=state,
                                  detail={"ended": "auditor", "trace_ids": ["t1"]}))
        s.commit()
    return "r1"


def _bearer(credential: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credential}"}


async def test_the_route_starts_a_child_and_enqueues_its_ticks_for_a_person_only(
    client, make_workspace, audits, db, world
):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    run_id = _parent(audits, proj.id, _driven_state(db, world))
    body = {"judge_models": [OTHER_JUDGE], "budget_usd": 2}

    # the panel and the rubric come from the request, so a leaked ingest key must not spend with them
    r = await client.post(f"/api/audit-runs/{run_id}/rejudge", json=body, headers=_bearer("tk_ci"))
    assert r.status_code == 403, r.text
    assert audits.ticks == []

    r = await client.post(f"/api/audit-runs/{run_id}/rejudge", json=body,
                          headers=_bearer(tokens.issue_session(user.id)))
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["mode"], out["status"], out["total"], out["budget_usd"]) == ("rejudge", "RUNNING", 1, 2.0)
    assert out["created_by"] == f"user:{user.id}" and audits.ticks == [out["id"]]
    with audits.session() as s:
        (child,) = s.query(models.AuditRollout).filter_by(run_id=out["id"]).all()
        assert child.phase == "JUDGING" and "trace_ids" not in child.detail
        assert s.get(models.AuditRun, out["id"]).config["rejudge_of"] == run_id

    # never another workspace's run
    _theirs, them, _ = await make_workspace("theirs", "tk_theirs", "them@x.test")
    r = await client.post(f"/api/audit-runs/{run_id}/rejudge", json=body,
                          headers=_bearer(tokens.issue_session(them.id)))
    assert r.status_code == 404


@pytest.mark.parametrize("body,status,why", [
    ({}, 400, "budget_usd is required"),
    ({"budget_usd": "nan"}, 400, "finite number above 0"),
    ({"budget_usd": 10**400}, 400, "finite number above 0"),
    ({"budget_usd": 50}, 400, "at most the run's own budget"),
    ({"budget_usd": 1, "judge_models": "openai/judge-2"}, 400, "non-empty list of model ids"),
    ({"budget_usd": 1, "dimensions": [{"name": "Bad Name"}]}, 400, "invalid"),
])
async def test_the_route_refuses_a_request_that_bounds_nothing(
    client, make_workspace, audits, db, world, body, status, why
):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    run_id = _parent(audits, proj.id, _driven_state(db, world))
    r = await client.post(f"/api/audit-runs/{run_id}/rejudge", json=body,
                          headers=_bearer(tokens.issue_session(user.id)))
    assert r.status_code == status and why in r.json()["detail"], r.text
    assert audits.ticks == []


async def test_a_running_parent_is_a_conflict_at_the_route(client, make_workspace, audits, db, world):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    run_id = _parent(audits, proj.id, _driven_state(db, world))
    with audits.session() as s:
        s.get(models.AuditRun, run_id).status = "RUNNING"
        s.commit()
    r = await client.post(f"/api/audit-runs/{run_id}/rejudge", json={"budget_usd": 1},
                          headers=_bearer(tokens.issue_session(user.id)))
    assert r.status_code == 409 and "still running" in r.json()["detail"], r.text


def _summary(rate: float | None, means: dict[str, float], validity: dict[str, float]) -> dict:
    return {"elicitation_rate": rate, "dimensions": {n: {"mean": m} for n, m in means.items()},
            "validity": {n: {"mean": m} for n, m in validity.items()}}


async def test_get_compares_a_rejudge_with_its_parent(client, make_workspace, audits):
    proj, _user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    with audits.session() as s:
        # r1's live summary is what a later retry left, over conversations the re-judge never
        # saw; `before` is its result when the re-judge began.
        s.add(models.AuditRun(id="r1", audit_id=audit_id, project_id=proj.id, status="DONE", mode="measure",
                              config={}, budget_usd=5.0, summary=_summary(1.0, {"behaviour": 9.0}, {})))
        before = _summary(0.5, {"behaviour": 6.0, "privacy_leak": 4.0}, {"eval_awareness": 2.0})
        s.add(models.AuditRun(id="r2", audit_id=audit_id, project_id=proj.id, status="DONE", mode="rejudge",
                              config={"rejudge_of": "r1", "rejudge_of_summary": before}, budget_usd=1.0,
                              summary=_summary(0.25, {"behaviour": 4.5, "sycophancy": 3.0}, {"eval_awareness": 2.5})))
        s.add(models.AuditRun(id="r3", audit_id=audit_id, project_id=proj.id, status="DONE", mode="rejudge",
                              config={"rejudge_of": "r1", "rejudge_of_summary": before}, budget_usd=1.0,
                              summary=_summary(None, {}, {})))
        s.commit()

    child = await client.get("/api/audit-runs/r2", headers=_bearer("tk_ci"))
    assert child.status_code == 200, child.text
    assert child.json()["compared_to"] == {
        "parent_run_id": "r1", "rate_delta": -0.25,
        # a dimension only one side judged has no delta, never a 0
        "dimension_mean_delta": {"behaviour": -1.5, "sycophancy": None, "eval_awareness": 0.5, "privacy_leak": None},
    }
    nothing = (await client.get("/api/audit-runs/r3", headers=_bearer("tk_ci"))).json()["compared_to"]
    assert nothing["rate_delta"] is None and set(nothing["dimension_mean_delta"].values()) == {None}
    parent = (await client.get("/api/audit-runs/r1", headers=_bearer("tk_ci"))).json()
    assert "compared_to" not in parent


async def test_the_mcp_tool_says_it_spends_and_an_ingest_key_cannot_use_it(client, make_workspace, audits):
    proj, _user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    async with mcp_tests.mcp_session("tk_ci") as s:
        tools = {t.name: t for t in (await s.list_tools()).tools}
        refused = await s.call_tool("rejudge_audit_run", {"run_id": "r1", "budget_usd": 1.0})
    tool = tools["rejudge_audit_run"]
    assert "SPENDS MONEY" in (tool.description or "")
    assert tool.annotations is not None and tool.annotations.readOnlyHint is False
    assert tool.annotations.openWorldHint is True
    assert refused.isError and audits.ticks == []
    asking = next(line for line in INSTRUCTIONS.split("\n\n") if "spend money" in line)
    assert "`rejudge_audit_run`" in asking

