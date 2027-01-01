from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from tracely.api.routers import inbox
from tracely.auth import Principal
from tracely.infrastructure.db.models import Agent, GateRun, Incident


def test_drift_minimum_and_boundary():
    votes = [
        dict(trial=str(i), day="2026-11-25", period=i // 10, truth=True, panel={"judge": i > 0})
        for i in range(20)
    ]
    assert not list(inbox.drift(votes[:-1]))
    [(name, drop, _, _)] = inbox.drift(votes)
    assert (name, drop) == ("judge", 10)


@pytest.fixture
def feed(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/home.db")
    for cls in (Agent, GateRun, Incident, inbox.Autopilot, inbox.InboxState):
        cls.__table__.create(engine)
    db = sessionmaker(engine)
    monkeypatch.setattr(inbox, "SyncSessionLocal", db)
    monkeypatch.setattr(inbox, "active_members", lambda *_: [])
    monkeypatch.setattr(inbox.judge_monitor, "live", lambda *_: ({"records": []}, None))
    now = datetime.now(UTC)

    def finding(_, project):
        if project != "p":
            return []
        return [
            dict(id=str(i), name="Audit", agent="desk", at=now, run="r", status=status)
            for i, status in enumerate(["Fixed", "Unreviewed", "Regressed", "Dismissed"])
        ]

    monkeypatch.setattr(inbox.audit_inbox, "inbox", finding)
    with db() as s:
        s.add(Agent(id="a", project_id="p", slug="desk"))
        for i, status in enumerate(["FAIL", "PASS", "NO_COVERAGE"]):
            s.add(
                GateRun(
                    id=str(i),
                    project_id="p",
                    agent_id="a",
                    status=status,
                    git_ref=str(i // 2),
                    finished_at=now + timedelta(seconds=i),
                )
            )
        for i, trigger in enumerate(["gate_failed", "cost_spike"]):
            s.add(
                Incident(
                    id=str(i),
                    project_id="p",
                    name="Alert",
                    agent="desk",
                    trigger=trigger,
                    summary="summary",
                    severity="medium",
                    evidence="/gates/2",
                    opened_at=now,
                    last_seen_at=now,
                )
            )
        s.commit()
    return db


def test_dedup_and_workspace_isolation(feed):
    with feed() as s:
        assert not inbox.collect(s, "other", datetime.now(UTC))
        rows = list(inbox.collect(s, "p", datetime.now(UTC)).values())
        assert len(rows) == 3
        assert {r["href"] for r in rows} == {"/gates/2", "/trends?view=costs", "/findings?run=r"}
        assert any("2 open findings" in r["detail"] for r in rows)


def test_shared_edits_reject_stale_and_do_not_change_sources(feed):
    caller = Principal(project_id="p", user_id="u", role="OWNER", kind="local")
    row = inbox.read(inbox.Response(), caller)["items"][0]
    edit = inbox.Edit(project="p", id=row["id"], revision="", action="snooze", value="24")
    for patch in [dict(project="q"), dict(action="assign", value="outsider")]:
        with pytest.raises(HTTPException) as e:
            inbox.edit(edit.model_copy(update=patch), caller)
        assert e.value.status_code in (409, 422)
    saved = inbox.edit(edit, caller)["items"][0]
    assert saved["snoozedUntil"]
    with pytest.raises(HTTPException) as e:
        inbox.edit(edit, caller)
    assert e.value.status_code == 409
    for action in ["resolve", "reopen"]:
        saved = inbox.edit(
            edit.model_copy(update=dict(action=action, revision=saved["revision"])), caller
        )["items"][0]
        assert saved["resolved"] == (action == "resolve")
        assert not saved["snoozedUntil"]
    with feed() as s:
        assert s.get(GateRun, "2").status == "NO_COVERAGE"
        assert not s.get(Incident, "0").resolved_at


def test_watch_alert_survives_empty_scans_and_deduplicates(feed):
    with feed() as s:
        watch = dict(
            ref="ref",
            title="Refund",
            agent="desk",
            version="version",
            label="v2",
            pair="pair",
            lastMatch=1234,
        )
        s.add(
            inbox.Autopilot(
                project_id="p",
                enabled=False,
                revision="r",
                due=0,
                budget=2,
                history=[dict(patterns=[], watches=[watch])],
            )
        )
        s.commit()

        def alerts():
            return [
                r
                for r in inbox.collect(s, "p", datetime.now(UTC)).values()
                if r["kind"] == "Autopilot"
            ]

        [item] = alerts()
        assert "v2" in item["detail"] and item["priority"] == "high"
        assert alerts() == [item]
        assert not inbox.collect(s, "other", datetime.now(UTC))
        pilot = s.get(inbox.Autopilot, "p")
        pilot.history = [
            dict(
                patterns=[dict(ref="ref", scenario="draft", recurring=True)],
                watches=[dict(watch, matches=2)],
            )
        ]
        s.commit()
        assert alerts() == [item]
