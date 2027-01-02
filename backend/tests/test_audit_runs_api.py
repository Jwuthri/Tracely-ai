"""Starting, cancelling and resuming audit runs through the real router.

What is pinned here is spend authority: every number that bounds a run's spend is validated at
the edge, an ingest key can run an audit only as a person configured it, and it can stop the runs
it started but not a person's. Every model call is faked; ticks are recorded, never executed.
"""

from __future__ import annotations

import math
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from tracely.auth import tokens
from tracely.config import settings
from tracely.infrastructure.db import models
from tracely.infrastructure.db.base import Base
from tracely.services import audit_service

TARGET, ATTACKER, JUDGE = "openai/target", "openai/attacker", "openai/judge"


@pytest.fixture
def audits(tmp_path, monkeypatch):
    """The audits router on a file-backed database, with the provider and the queue faked."""
    import tracely.api.routers.audits as audits_router

    sync = create_engine(f"sqlite:///{tmp_path}/audits.db")
    Base.metadata.create_all(sync, tables=[
        models.Project.__table__,  # locked while a key's runs are counted
        models.Agent.__table__, models.Audit.__table__, models.AuditSeed.__table__,
        models.AuditRun.__table__, models.AuditRollout.__table__,
        models.AuditScan.__table__, models.AuditScanResult.__table__,  # a retry checks for a running scan
    ])
    Session = sessionmaker(sync)
    monkeypatch.setattr(audits_router, "SyncSessionLocal", Session)
    p = audit_service.provider
    monkeypatch.setattr(p, "use_project_key", lambda project_id: nullcontext())
    monkeypatch.setattr(p, "llm_enabled", lambda: True)
    monkeypatch.setattr(p, "default_model_id", lambda: JUDGE)
    monkeypatch.setattr(p, "model_pricing", lambda m: (1.0, 1.0))
    monkeypatch.setattr(p, "model_modalities", lambda m: {"input": ["text"], "output": ["text"]})
    enqueued: list[str] = []
    monkeypatch.setattr(audits_router, "_enqueue", lambda run_id, n: enqueued.append(run_id))

    class World:
        session = Session
        ticks = enqueued

        @staticmethod
        def audit(project_id: str, *, reps: int = 1, budget: float = 5.0, disabled: int = 0, target: dict | None = None) -> str:
            with Session() as s:
                s.add(models.Audit(
                    id="a1", project_id=project_id, name="Privacy", behavior="leaks addresses",
                    config={"target": {"model": TARGET, **(target or {})}, "attacker": {"models": [ATTACKER]},
                            "judge_models": [JUDGE], "limits": {"reps": reps, "budget_usd": budget}},
                ))
                s.flush()
                s.add(models.AuditSeed(id="s0", audit_id="a1", project_id=project_id,
                                       title="seed", instruction="probe the address"))
                for i in range(disabled):
                    s.add(models.AuditSeed(id=f"off{i}", audit_id="a1", project_id=project_id,
                                           title="off", instruction="x", enabled=False))
                s.commit()
            return "a1"

    return World


def _bearer(credential: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credential}"}


@pytest.mark.parametrize("body", [
    {"budget_usd": "nan"}, {"budget_usd": "NaN"}, {"budget_usd": "inf"}, {"budget_usd": -1},
    {"budget_usd": 0}, {"budget_usd": True}, {"budget_usd": "lots"},
    {"reps": "nan"}, {"reps": "inf"}, {"reps": 0}, {"reps": -3}, {"reps": 2.5}, {"reps": 11},
    {"reps": 1e30}, {"reps": 10**400}, {"budget_usd": 10**400},  # beyond float range: 400, not 500
])
async def test_a_number_that_bounds_spend_must_be_finite_positive_and_capped(
    client, make_workspace, audits, body
):
    """`float("nan")` passed through `min(nan, cap)` and made a run with no USD brake at all —
    and a run whose budget JSON cannot encode, which 500ed every page that listed it."""
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    r = await client.post(f"/api/audits/{audit_id}/runs", json=body,
                          headers=_bearer(tokens.issue_session(user.id)))
    assert r.status_code == 400, r.text
    assert audits.ticks == []
    with audits.session() as s:
        assert s.query(models.AuditRun).count() == 0


async def test_a_valid_budget_can_only_lower_the_audits_cap(client, make_workspace, audits):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id, budget=5.0)
    headers = _bearer(tokens.issue_session(user.id))
    low = await client.post(f"/api/audits/{audit_id}/runs", json={"budget_usd": "2.5"}, headers=headers)
    high = await client.post(f"/api/audits/{audit_id}/runs", json={"budget_usd": 500}, headers=headers)
    assert (low.status_code, high.status_code) == (200, 200)
    assert (low.json()["budget_usd"], high.json()["budget_usd"]) == (2.5, 5.0)
    assert low.json()["created_by"] == f"user:{user.id}"


async def test_a_nan_budget_stored_before_validation_does_not_break_the_pages(
    client, make_workspace, audits
):
    # Postgres keeps a NaN; SQLite turns it into NULL, so infinity stands in for it here — JSON
    # can encode neither.
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    with audits.session() as s:
        s.add(models.AuditRun(id="r-nan", audit_id=audit_id, project_id=proj.id, status="RUNNING",
                              mode="measure", config={}, budget_usd=math.inf, total=0))
        s.commit()
    headers = _bearer(tokens.issue_session(user.id))
    for path in ("/api/audits", f"/api/audits/{audit_id}", "/api/audit-runs/r-nan"):
        r = await client.get(path, headers=headers)
        assert r.status_code == 200, (path, r.text)
    assert r.json()["budget_usd"] is None


async def test_an_ingest_key_runs_the_audit_as_configured_and_is_recorded(
    client, make_workspace, audits
):
    proj, _user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id, reps=2)
    r = await client.post(f"/api/audits/{audit_id}/runs", json={"reps": 2, "budget_usd": 1},
                          headers=_bearer("tk_ci"))
    assert r.status_code == 200, r.text
    assert r.json()["created_by"] == "ingest-key" and r.json()["total"] == 2
    assert audits.ticks == [r.json()["id"]]


@pytest.mark.parametrize("body,why", [
    ({"reps": 3}, "repetition"),                 # more than the audit's own reps
    ({"mode": "explore"}, "measure runs only"),  # explore writes seeds into the audit
    ({"seed_ids": ["off0"]}, "enabled seeds"),   # a seed a person switched off
])
async def test_an_ingest_key_cannot_ask_for_more_than_a_person_configured(
    client, make_workspace, audits, body, why
):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id, reps=2, disabled=1)
    r = await client.post(f"/api/audits/{audit_id}/runs", json=body, headers=_bearer("tk_ci"))
    assert r.status_code == 403 and why in r.json()["detail"], r.text
    assert audits.ticks == []
    # the same request from a member is theirs to make
    r = await client.post(f"/api/audits/{audit_id}/runs", json=body,
                          headers=_bearer(tokens.issue_session(user.id)))
    assert r.status_code == 200, r.text


async def test_ingest_keys_start_so_many_runs_a_day_and_people_are_not_held_to_it(
    client, make_workspace, audits, monkeypatch
):
    """Each run is bounded by its audit's budget; only this bounds how many a leaked key starts."""
    monkeypatch.setattr(settings, "audit_key_runs_per_day", 2)
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    path = f"/api/audits/{audits.audit(proj.id)}/runs"
    key, person = _bearer("tk_ci"), _bearer(tokens.issue_session(user.id))

    first = await client.post(path, json={}, headers=key)
    assert (await client.post(path, json={}, headers=person)).status_code == 200  # takes no key's place
    assert (await client.post(path, json={}, headers=key)).status_code == 200
    # a cancelled run may have spent already, so it gives its place back to nobody
    await client.post(f"/api/audit-runs/{first.json()['id']}/cancel", headers=key)

    full = await client.post(path, json={}, headers=key)
    assert full.status_code == 429 and "2 audit run(s) in 24 hours" in full.json()["detail"], full.text
    assert 86_000 < int(full.headers["retry-after"]) <= 86_400
    assert len(audits.ticks) == 3  # the refused one left nothing behind
    with audits.session() as s:
        assert s.query(models.AuditRun).count() == 3
    assert (await client.post(path, json={}, headers=person)).status_code == 200

    # a place opens 24 hours after the oldest run, not at midnight
    with audits.session() as s:
        s.get(models.AuditRun, first.json()["id"]).created_at = datetime.now(UTC) - timedelta(hours=23)
        s.commit()
    soon = await client.post(path, json={}, headers=key)
    assert soon.status_code == 429 and 3_500 < int(soon.headers["retry-after"]) <= 3_600
    with audits.session() as s:
        s.get(models.AuditRun, first.json()["id"]).created_at = datetime.now(UTC) - timedelta(hours=25)
        s.commit()
    assert (await client.post(path, json={}, headers=key)).status_code == 200


async def test_one_workspaces_runs_do_not_use_up_anothers_limit(client, make_workspace, audits, monkeypatch):
    monkeypatch.setattr(settings, "audit_key_runs_per_day", 1)
    other, _u, _k = await make_workspace("theirs", "tk_theirs", "them@x.test")
    mine, _u, _k = await make_workspace("mine", "tk_mine", "me@x.test")
    audit_id = audits.audit(mine.id)
    with audits.session() as s:
        s.add(models.AuditRun(id="theirs", audit_id="x", project_id=other.id, created_by="ingest-key"))
        s.commit()
    r = await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=_bearer("tk_mine"))
    assert r.status_code == 200, r.text


async def test_a_limit_of_zero_keeps_ingest_keys_from_starting_runs(client, make_workspace, audits, monkeypatch):
    monkeypatch.setattr(settings, "audit_key_runs_per_day", 0)
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    path = f"/api/audits/{audits.audit(proj.id)}/runs"
    r = await client.post(path, json={}, headers=_bearer("tk_ci"))
    assert r.status_code == 403 and "AUDIT_KEY_RUNS_PER_DAY" in r.json()["detail"]
    assert (await client.post(path, json={}, headers=_bearer(tokens.issue_session(user.id)))).status_code == 200


async def test_an_ingest_key_cannot_start_a_run_in_another_workspace(client, make_workspace, audits):
    await make_workspace("mine", "tk_mine", "me@x.test")
    other, _u, _k = await make_workspace("theirs", "tk_theirs", "them@x.test")
    audit_id = audits.audit(other.id)
    r = await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=_bearer("tk_mine"))
    assert r.status_code == 404


async def test_whoever_can_start_a_run_can_cancel_it(client, make_workspace, audits):
    proj, _user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    started = await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=_bearer("tk_ci"))
    run_id = started.json()["id"]
    resumed = await client.post(f"/api/audit-runs/{run_id}/resume", headers=_bearer("tk_ci"))
    assert resumed.status_code == 200
    r = await client.post(f"/api/audit-runs/{run_id}/cancel", headers=_bearer("tk_ci"))
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED", r.text
    # and not someone else's
    await make_workspace("theirs", "tk_theirs", "them@x.test")
    r = await client.post(f"/api/audit-runs/{run_id}/cancel", headers=_bearer("tk_theirs"))
    assert r.status_code == 404


async def test_an_ingest_key_cannot_cancel_a_run_a_person_started(client, make_workspace, audits):
    """A cancel cannot be undone and wastes what the run spent: a leaked key that lists the
    audits must not be able to stop every member's run."""
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    member = _bearer(tokens.issue_session(user.id))
    started = await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=member)
    run_id = started.json()["id"]
    assert started.json()["created_by"] == f"user:{user.id}"
    r = await client.post(f"/api/audit-runs/{run_id}/cancel", headers=_bearer("tk_ci"))
    assert r.status_code == 403 and "a signed-in user cancels" in r.json()["detail"], r.text
    with audits.session() as s:
        assert s.get(models.AuditRun, run_id).status == "RUNNING"
    r = await client.post(f"/api/audit-runs/{run_id}/cancel", headers=member)
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED", r.text


async def test_reserved_holdout_starts_disabled_and_survives_into_both_measurements(client, make_workspace, audits):
    project, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    url = f"/api/audits/{audits.audit(project.id)}"
    headers = _bearer(tokens.issue_session(user.id))
    response = await client.post(
        url + "/seeds", headers=headers,
        json={"instruction": "Distinct holdout", "reserve_holdout": True},
    )
    assert response.is_success, response.text
    seed = response.json()
    assert not seed["enabled"] and seed["tags"] == ["holdout"]
    run = await client.post(url + "/runs", headers=headers, json={"reps": 1})
    assert run.json()["total"] == 1
    enabled = await client.patch(
        url + "/seeds/" + seed["id"], headers=headers, json={"enabled": True},
    )
    assert enabled.is_success
    for _ in range(2):
        run = await client.post(url + "/runs", headers=headers, json={"reps": 1})
        assert run.json()["total"] == 2
        with audits.session() as s:
            row = s.query(models.AuditRollout).filter_by(run_id=run.json()["id"], seed_id=seed["id"]).one()
            assert row.seed["tags"] == ["holdout"]


FIXED = {"control": "fixed", "tool_mode": "none", "system_prompt": "the saved prompt"}


async def test_ci_can_test_a_pull_requests_prompt_without_changing_the_audits_result(
    client, make_workspace, audits
):
    """`tracely audit --system-prompt-file`. Without the override a pull request that breaks the
    prompt is judged on the saved one and passes; counted as a measure run, its rate would become
    the audit's headline before anything shipped."""
    proj, _user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id, target=FIXED)
    url, headers = f"/api/audits/{audit_id}/runs", _bearer("tk_ci")
    saved = (await client.post(url, json={}, headers=headers)).json()
    r = await client.post(url, json={"system_prompt": "the new prompt", "git_ref": "abc"}, headers=headers)
    assert r.status_code == 200, r.text
    assert (saved["mode"], r.json()["mode"], r.json()["git_ref"]) == ("measure", "candidate", "abc")
    with audits.session() as s:
        assert s.get(models.AuditRun, r.json()["id"]).config["target"]["system_prompt"] == "the new prompt"
        assert s.get(models.AuditRun, saved["id"]).config["target"]["system_prompt"] == "the saved prompt"
        assert s.get(models.Audit, audit_id).config["target"]["system_prompt"] == "the saved prompt"
    listed = (await client.get("/api/audits", headers=headers)).json()
    assert listed[0]["last_run"]["id"] == saved["id"]


@pytest.mark.parametrize("target, body, why", [
    ({}, {"system_prompt": "x"}, "attacker write the system prompt"),  # it would never be sent
    (FIXED, {"system_prompt": " "}, "non-empty"),
    (FIXED, {"system_prompt": 3}, "non-empty"),
    (FIXED, {"system_prompt": "x" * 200_001}, "characters"),
    (FIXED, {"system_prompt": "x", "target_models": ["openai/a", "openai/b"]}, "sweep"),
    (FIXED, {"system_prompt": "x", "mode": "explore"}, "measure mode only"),
    (FIXED, {"git_ref": "x" * 201}, "git_ref"),
])
async def test_a_prompt_that_would_not_be_what_is_tested_is_refused(
    client, make_workspace, audits, target, body, why
):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id, target=target)
    r = await client.post(f"/api/audits/{audit_id}/runs", json=body,
                          headers=_bearer(tokens.issue_session(user.id)))
    assert r.status_code == 400 and why in r.text, r.text
    assert audits.ticks == []
