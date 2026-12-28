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
