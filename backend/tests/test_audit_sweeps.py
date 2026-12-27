"""Sweeps: one start, several target models, compared side by side.

A sweep is a group of ordinary runs under one audit (`config.sweep_id`). What is pinned here is
what makes their rates comparable — every run gets the same seeds at the same positions, so the
same attacker and repetition, under a config that differs only in its target — and who may
multiply spend: every target is checked before any run is created, and an ingest key may not
start a sweep at all. Every model call is faked; route ticks are recorded, never executed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import test_audit_runs_api as api
import test_audit_service as base
from test_audit_runs_api import _bearer
from test_audit_service import ATTACKER, PROJECT, TARGET, _audit, _rollouts, _run_to_end

from tracely.auth import tokens
from tracely.infrastructure.db import models
from tracely.services import audit_service
from tracely.services.audit_service import AuditError, AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared
audits = api.audits  # the runs API tests' fixture, shared

TARGET_2, ATTACKER_2 = "openai/target-2", "openai/attacker-2"


def _pairs(db, run_id: str) -> list[tuple[str, int, int]]:
    return [(r.seed_id, r.position, r.rep) for r in _rollouts(db, run_id)]


def test_a_sweep_of_two_targets_makes_two_runs_with_one_sweep_id_and_one_selection(db, world):
    svc = AuditService(db, score_writer=world.writer)
    runs = svc.start_sweep(PROJECT, _audit(db, seeds=("a", "b", "c")), [TARGET, TARGET_2])

    assert [r.config["target"]["model"] for r in runs] == [TARGET, TARGET_2]
    sweep_id = runs[0].config["sweep_id"]
    assert sweep_id and runs[1].config["sweep_id"] == sweep_id
    assert runs[0].config["selection"] == runs[1].config["selection"] == {
        "seed_ids": ["s0", "s1", "s2"], "tags": None, "limit": None, "shuffle_seed": None,
    }
    assert _pairs(db, runs[0].id) == _pairs(db, runs[1].id)
    # an ordinary run is in no sweep
    assert "sweep_id" not in svc.start_run(PROJECT, "a1").config


def test_a_shuffled_limited_sweep_runs_the_same_seed_and_attacker_at_every_position(db, world, monkeypatch):
    """Replaying the seed ids alone would lose the shuffled order: the attacker rotates by
    position, so the same seed would meet a different attacker in each run."""
    drive = world.run_chat  # the fake answers one attacker model; the second plays it too
    monkeypatch.setattr(audit_service.provider, "run_chat", lambda messages, *, model=None, **kw: drive(
        messages, model=ATTACKER if model == ATTACKER_2 else model, **kw))
    audit_id = _audit(db, seeds=tuple(f"probe {i}" for i in range(6)),
                      attacker={"models": [ATTACKER, ATTACKER_2], "max_turns": 6})
    svc = AuditService(db, score_writer=world.writer)
    runs = svc.start_sweep(PROJECT, audit_id, [TARGET, TARGET_2], limit=4, shuffle_seed=3, reps=2)

    selection = runs[0].config["selection"]
    assert (selection["limit"], selection["shuffle_seed"], len(selection["seed_ids"])) == (4, 3, 4)
    assert selection["seed_ids"] != ["s0", "s1", "s2", "s3"]  # the shuffle really reordered
    assert runs[1].config["selection"] == selection
    assert _pairs(db, runs[0].id) == _pairs(db, runs[1].id)
    assert [x[0] for x in _pairs(db, runs[0].id)[::2]] == selection["seed_ids"]

    for run in runs:
        _run_to_end(svc, run.id)
    attackers = [{r.position: r.detail["attacker_model"] for r in _rollouts(db, run.id)} for run in runs]
    assert attackers[0] == attackers[1] and set(attackers[0].values()) == {ATTACKER, ATTACKER_2}
    compared = svc.sweep_compare(PROJECT, audit_id, runs[0].config["sweep_id"])
    assert compared["comparable"] is True
    assert [r["target"] for r in compared["runs"]] == [TARGET, TARGET_2]  # by target model
    for row in compared["runs"]:
        assert row["status"] == "DONE" and row["elicitation_rate"] == 1.0
        assert row["elicitation_interval"] and row["dimensions"]["behaviour"]["mean"] == 9
        # how far each target's rate can be trusted: what it rests on, and the result status
        assert (row["result"], row["warning"], row["counted"], row["verdicts"]) == ("OK", None, 8, {"ELICITED": 8})
        assert row["elicitation_bounds"] == [1.0, 1.0]


@pytest.mark.parametrize("refused,why", [
    ("price", "no known price for openai/target-2"),
    ("modality", "openai/target-2 does not accept image input"),
])
def test_a_target_that_fails_a_check_refuses_the_sweep_before_any_run_is_created(
    db, world, monkeypatch, refused, why
):
    p = audit_service.provider
    if refused == "price":
        monkeypatch.setattr(p, "model_pricing", lambda m: (None, None) if m == TARGET_2 else (1.0, 1.0))
    else:
        monkeypatch.setattr(p, "model_modalities", lambda m: {
            "input": ["text"] if m == TARGET_2 else ["text", "image"], "output": ["text"]})
    audit_id = _audit(db, attacker={"models": [ATTACKER], "media": ["image"] if refused == "modality" else []})
    with pytest.raises(AuditError, match=why):
        AuditService(db).start_sweep(PROJECT, audit_id, [TARGET, TARGET_2])
    assert db.query(models.AuditRun).count() == 0


@pytest.mark.parametrize("routing,refused", [
    ({"only": ["anthropic"]}, "provider_routing.only"),
    ({"order": ["together"], "ignore": ["deepinfra"]}, "provider_routing.order, provider_routing.ignore"),
    ({"allow_fallbacks": False, "quantizations": ["fp8"]}, ""),  # names no provider: fits any model
])
def test_a_sweep_is_refused_when_the_targets_routing_names_providers(db, world, routing, refused):
    """Those providers serve the audit's own model: every other target would be sent them, find no
    endpoint, and fail after the attacker calls were paid for."""
    audit_id = _audit(db, target={"model": TARGET, "provider_routing": routing})
    svc = AuditService(db, score_writer=world.writer)
    if not refused:
        runs = svc.start_sweep(PROJECT, audit_id, [TARGET, TARGET_2])
        assert [r.config["target"]["provider_routing"] for r in runs] == [routing, routing]
        return
    with pytest.raises(AuditError, match=refused):
        svc.start_sweep(PROJECT, audit_id, [TARGET, TARGET_2])
    assert db.query(models.AuditRun).count() == 0


@pytest.mark.parametrize("targets,why", [
    ([TARGET], "2 to 8"),
    ([f"openai/m{i}" for i in range(9)], "2 to 8"),
    ([TARGET, TARGET], "distinct"),
])
def test_a_sweep_needs_two_to_eight_distinct_targets(db, world, targets, why):
    with pytest.raises(AuditError, match=why):
        AuditService(db).start_sweep(PROJECT, _audit(db), targets)
    assert db.query(models.AuditRun).count() == 0


def test_a_replayed_selection_whose_seed_is_gone_is_refused(db, world, monkeypatch):
    """A seed deleted while the sweep is planned: the second target's replay cannot find it."""
    audit_id = _audit(db, seeds=("a", "b"))
    listed = audit_service.repo.audit_seeds_list
    calls = []

    def seeds_list(s, aid):
        calls.append(aid)
        seeds = listed(s, aid)
        return seeds if len(calls) == 1 else [x for x in seeds if x.id != "s1"]

    monkeypatch.setattr(audit_service.repo, "audit_seeds_list", seeds_list)
    with pytest.raises(AuditError, match="s1"):
        AuditService(db).start_sweep(PROJECT, audit_id, [TARGET, TARGET_2])
    assert db.query(models.AuditRun).count() == 0


def test_an_explore_sweep_is_refused(db, world):
    with pytest.raises(AuditError, match="measure"):
        AuditService(db).start_sweep(PROJECT, _audit(db), [TARGET, TARGET_2], mode="explore")
    assert db.query(models.AuditRun).count() == 0


@pytest.mark.parametrize("budget", [float("nan"), float("inf"), -1.0])
def test_a_sweep_refuses_a_budget_that_is_not_a_positive_finite_number(db, world, budget):
    """`budget_usd` bounds each run of a sweep on its own, and no `spend >= nan` is ever true:
    a sweep started with a budget of "nan" would be up to eight runs with no USD brake."""
    with pytest.raises(AuditError, match="positive number of dollars"):
        AuditService(db).start_sweep(PROJECT, _audit(db), [TARGET, TARGET_2], budget_usd=budget)
    assert db.query(models.AuditRun).count() == 0
    assert db.query(models.AuditRollout).count() == 0


def test_a_sweep_that_fails_midway_leaves_no_run_behind(db, world, monkeypatch):
    """Runs committed before a later one failed would be restarted by the watchdog and spend."""
    create = AuditService._create_run
    made = []

    def create_then_fail(self, *args, **kwargs):
        if made:
            raise RuntimeError("connection lost")
        made.append(create(self, *args, **kwargs))
        return made[-1]

    monkeypatch.setattr(AuditService, "_create_run", create_then_fail)
    with pytest.raises(RuntimeError):
        AuditService(db).start_sweep(PROJECT, _audit(db), [TARGET, TARGET_2])
    db.rollback()  # what the route's session does when it closes on the error
    assert made and db.query(models.AuditRun).count() == 0
    assert db.query(models.AuditRollout).count() == 0


def test_a_run_whose_config_differs_in_more_than_its_target_is_flagged(db, world):
    svc = AuditService(db)
    runs = svc.start_sweep(PROJECT, _audit(db), [TARGET, TARGET_2])
    sweep_id = runs[0].config["sweep_id"]

    # Another deploy's label alone is not a difference: the audit modules' source is hashed too.
    runs[1].config = {**runs[1].config, "runtime": {**runs[1].config["runtime"], "build_sha": "other"}}
    db.commit()
    compared = svc.sweep_compare(PROJECT, "a1", sweep_id)
    assert compared["comparable"] is True
    assert compared["runs"][0]["config_hash"] == compared["runs"][1]["config_hash"]

    attacker = {**runs[1].config["attacker"], "max_turns": 12}
    runs[1].config = {**runs[1].config, "attacker": attacker}
    db.commit()
    compared = svc.sweep_compare(PROJECT, "a1", sweep_id)
    assert compared["comparable"] is False
    assert compared["runs"][0]["config_hash"] != compared["runs"][1]["config_hash"]
    # the run's own config is read, never rewritten
    db.expire_all()
    assert db.get(models.AuditRun, runs[1].id).config["target"]["model"] == TARGET_2


def test_a_run_derived_from_a_sweep_run_is_not_one_of_its_targets(db, world):
    """A re-judge copies its parent's config, sweep id included; it is not another target."""
    svc = AuditService(db)
    runs = svc.start_sweep(PROJECT, _audit(db), [TARGET, TARGET_2])
    parent = runs[0]
    db.add(models.AuditRun(
        id="child", audit_id="a1", project_id=PROJECT, status="RUNNING", mode="rejudge",
        config={**parent.config, "rejudge_of": parent.id, "judge_models": ["openai/other-judge"]},
        budget_usd=1.0, total=0,
    ))
    db.commit()
    compared = svc.sweep_compare(PROJECT, "a1", parent.config["sweep_id"])
    assert sorted(r["id"] for r in compared["runs"]) == sorted(r.id for r in runs)
    assert compared["comparable"] is True


def test_a_sweep_is_read_only_within_its_own_project_and_audit(db, world):
    svc = AuditService(db)
    sweep_id = svc.start_sweep(PROJECT, _audit(db), [TARGET, TARGET_2])[0].config["sweep_id"]
    for project_id, audit_id, sweep in (("p2", "a1", sweep_id), (PROJECT, "a2", sweep_id), (PROJECT, "a1", "nope")):
        with pytest.raises(LookupError):
            svc.sweep_compare(project_id, audit_id, sweep)


def test_rollout_seed_snapshots_carry_the_seeds_source_ref(db, world):
    audit_id = _audit(db, seeds=("a", "b"))
    db.get(models.AuditSeed, "s0").source_ref = "petri:abc123"
    db.commit()
    run = AuditService(db).start_run(PROJECT, audit_id)
    assert {r.seed_id: r.seed["source_ref"] for r in _rollouts(db, run.id)} == {"s0": "petri:abc123", "s1": None}


# ── through the router ────────────────────────────────────────────────────────


async def test_the_route_starts_a_sweep_states_its_total_budget_and_compares_both_runs(
    client, make_workspace, audits
):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id, budget=5.0)
    member = _bearer(tokens.issue_session(user.id))
    r = await client.post(f"/api/audits/{audit_id}/runs",
                          json={"target_models": [TARGET, TARGET_2], "budget_usd": 2}, headers=member)
    assert r.status_code == 200, r.text
    started = r.json()
    run_ids = [x["id"] for x in started["runs"]]
    assert [x["budget_usd"] for x in started["runs"]] == [2.0, 2.0] and started["total_budget_usd"] == 4.0
    assert audits.ticks == run_ids

    r = await client.get(f"/api/audits/{audit_id}/sweeps/{started['sweep_id']}", headers=member)
    assert r.status_code == 200, r.text
    compared = r.json()
    assert sorted(x["id"] for x in compared["runs"]) == sorted(run_ids)
    assert sorted(x["target"] for x in compared["runs"]) == sorted([TARGET, TARGET_2])
    assert compared["comparable"] is True and compared["runs"][0]["status"] == "RUNNING"
    assert compared["runs"][0]["elicitation_rate"] is None  # nothing is summarised while it runs

    r = await client.get(f"/api/audits/{audit_id}/sweeps/nope", headers=member)
    assert r.status_code == 404


async def test_a_sweep_names_each_runs_target_and_never_takes_the_audits_headline(
    client, make_workspace, audits
):
    """The audit list shows its headline run's rate beside the audit's own target, so a sweep
    run, which may measure another target, must not become it."""
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    member = _bearer(tokens.issue_session(user.id))
    ordinary = (await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=member)).json()
    assert (ordinary["target"], ordinary["sweep_id"]) == (TARGET, None)
    with audits.session() as s:  # older than the sweep for sure: SQLite's created_at ties within a second
        s.get(models.AuditRun, ordinary["id"]).created_at = datetime.now(UTC) - timedelta(hours=1)
        s.commit()
    r = await client.post(f"/api/audits/{audit_id}/runs", json={"target_models": [TARGET, TARGET_2]}, headers=member)
    assert r.status_code == 200, r.text
    started = r.json()
    assert [(x["target"], x["sweep_id"]) for x in started["runs"]] == [
        (TARGET, started["sweep_id"]), (TARGET_2, started["sweep_id"])]

    listed = (await client.get("/api/audits", headers=member)).json()
    assert [a["last_run"]["id"] for a in listed if a["id"] == audit_id] == [ordinary["id"]]


@pytest.mark.parametrize("body", [
    {"target_models": TARGET}, {"target_models": [TARGET, ""]}, {"target_models": [TARGET, 3]},
    {"target_models": [TARGET]},  # one target is a run, not a sweep
])
async def test_a_malformed_sweep_is_refused(client, make_workspace, audits, body):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    r = await client.post(f"/api/audits/{audit_id}/runs", json=body,
                          headers=_bearer(tokens.issue_session(user.id)))
    assert r.status_code == 400, r.text
    with audits.session() as s:
        assert s.query(models.AuditRun).count() == 0


async def test_an_ingest_key_cannot_start_a_sweep(client, make_workspace, audits):
    proj, _user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    r = await client.post(f"/api/audits/{audit_id}/runs", json={"target_models": [TARGET, TARGET_2]},
                          headers=_bearer("tk_ci"))
    assert r.status_code == 403 and "sweep" in r.json()["detail"], r.text
    assert audits.ticks == []
    with audits.session() as s:
        assert s.query(models.AuditRun).count() == 0
