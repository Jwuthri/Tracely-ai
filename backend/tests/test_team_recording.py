from fastapi.testclient import TestClient
from fastapi import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from test_agent_team import action, body, events, journey
from test_agent_team import setup as setup
from tracely.api.auth import get_principal
from tracely.api.routers import agent_team as team
from tracely.auth import Principal
from tracely.infrastructure.db.models import TeamRecording


def test_recording_isolation_and_fork(setup, tmp_path, monkeypatch):
    app, run, calls, replies = setup
    engine = create_engine(f"sqlite:///{tmp_path}/captures")
    TeamRecording.__table__.create(engine)
    Session = sessionmaker(engine)
    monkeypatch.setattr(team, "SyncSessionLocal", Session)
    result = events(run(dict(body(), record=True)))
    rid = result[-1]["recording"]
    with Session() as s:
        parent = s.get(TeamRecording, rid).data
        assert parent["steps"][0]["inputs"] == calls[0][0]
        assert parent["status"] == "Refunded"
        assert "approve" not in parent
    branch = dict(body(), record=True, parent=rid, fork=4)
    assert run(dict(branch, prefix=journey[:1])).status_code == 422
    assert run(dict(branch, amount=500)).status_code == 409
    replies.append(action("refund", amount=245))
    child = events(run(branch))[-1]
    assert child["status"] == "Blocked" and len(calls) == 6
    with Session() as s:
        saved = s.get(TeamRecording, child["recording"]).data
        assert saved["parent"] == rid and saved["steps"][3]["replayed"]
        assert s.get(TeamRecording, rid).data == parent
    app.dependency_overrides[get_principal] = lambda: Principal(
        kind="local", project_id="foreign", role="OWNER", user_id="x"
    )
    assert run(branch).status_code == 404
    assert team.recordings(Response(), app.dependency_overrides[get_principal]()) == []


def test_regression_is_offline():
    data = body()
    data.pop("budget")
    data.pop("approve")
    check = team.Regression(**data, decisions=journey, expected="Refunded")
    assert team.verify(check, "p")["status"] == "PASS"
    check.decisions.pop()
    assert team.verify(check, "p")["status"] == "FAIL"


def test_time_travel_runs_fresh_suffix_and_preserves_edits(setup, tmp_path, monkeypatch):
    import json

    app, run, calls, replies = setup
    engine = create_engine(f"sqlite:///{tmp_path}/travel")
    TeamRecording.__table__.create(engine)
    session = sessionmaker(engine)
    monkeypatch.setattr(team, "SyncSessionLocal", session)
    parent = events(run(dict(body(), record=True)))[-1]["recording"]
    branch = dict(body(), record=True, parent=parent, fork=3)
    assert run(dict(body(), intervention={"memory": "not allowed"})).status_code == 422
    assert run(dict(branch, intervention={"forget": "approve"})).status_code == 422
    assert len(calls) == 5

    replies.extend(journey[3:])
    change = {"offline": True, "memory": "Customer needs a receipt"}
    out = events(run(dict(branch, intervention=change)))
    assert len(calls) == 7 and out[-1]["status"] == "Blocked"
    assert out[0]["event"]["facts"] == ["track", "screen"]
    assert out[0]["event"]["tool_result"] == "Unavailable before action"
    last_input = json.loads(calls[-1][0][-1]["content"])
    assert last_input["memory"] == change["memory"]
    assert last_input["handoffs"][-1]["tool_result"] == "Unavailable before action"

    # Branch again from Finance. Only the new role runs. Its memory and the
    # unavailable approval tool result are reconstructed from the saved prefix.
    replies.append(action("decline"))
    nested = events(run(dict(branch, parent=out[-1]["recording"], fork=4)))
    assert len(calls) == 8 and nested[-1]["status"] == "Declined"
    assert json.loads(calls[-1][0][-1]["content"]) == last_input
    with session() as s:
        assert s.get(TeamRecording, parent).data["status"] == "Refunded"
        saved = s.get(TeamRecording, nested[-1]["recording"]).data
        assert saved["steps"][3]["intervention"] == change
        assert saved["steps"][3]["replayed"] and not saved["steps"][4]["replayed"]

    replies.append(action("refund"))
    lost = events(run(dict(branch, fork=4, intervention={"forget": "track"})))
    assert lost[0]["event"]["facts"] == ["screen"]
    assert lost[-1]["status"] == "Blocked"
    replies.append(action("refund"))
    denied = events(run(dict(branch, fork=4, intervention={"permission": False})))
    assert denied[0]["event"]["issue"] == "Tool permission denied."
    assert "Finance" not in json.loads(calls[-1][0][-1]["content"])["permissions"]


def test_time_travel_regression_requires_aligned_changes(setup):
    app, _, calls, _ = setup
    data = body()
    data.pop("approve")
    data.pop("budget")
    check = dict(data, decisions=journey, expected="Blocked")
    with TestClient(app) as client:

        def verify(edits):
            return client.post("/api/agent-team/verify", json=dict(check, interventions=edits))

        assert verify([]).status_code == 422
        assert verify([None]).status_code == 422
        assert verify([{"offline": True}] + [None] * 4).status_code == 422
        assert verify([None] * 5).json()["status"] == "FAIL"
        assert verify([None] * 3 + [{"offline": True}, None]).json()["status"] == "PASS"
        assert verify([None] * 4 + [{"forget": "approve"}]).json()["status"] == "PASS"
        assert not calls
