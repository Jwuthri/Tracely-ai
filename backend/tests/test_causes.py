import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from test_agent_team import action, body, events, journey, setup as setup

from tracely.api.auth import get_principal
from tracely.api.routers import agent_team as team
from tracely.api.routers import causes
from tracely.auth import Principal
from tracely.infrastructure.db.models import TeamRecording


@pytest.fixture()
def saved(setup, tmp_path, monkeypatch):
    app, run, calls, replies = setup
    engine = create_engine(f"sqlite:///{tmp_path}/runs")
    TeamRecording.__table__.create(engine)
    session = sessionmaker(engine)
    monkeypatch.setattr(team, "SyncSessionLocal", session)
    monkeypatch.setattr(causes, "SyncSessionLocal", session)
    replies[3] = action("handoff", "Finance")
    result = events(run(dict(body(), record=True)))
    calls.clear()
    return result[-1]["recording"], app.dependency_overrides[get_principal](), calls, replies


def test_offline_and_isolated(saved):
    rid, caller, calls, _ = saved
    study = causes.Study(recording=rid)
    result = causes.compare(study, caller)
    assert result["control"]["status"] == "Blocked"
    assert result["branches"][0]["pairs"][0]["test"]["status"] == "Refunded"
    with pytest.raises(HTTPException) as error:
        causes.compare(study, Principal(kind="local", project_id="p2", role="OWNER", user_id="u"))
    assert error.value.status_code == 404 and not calls


def replay(rid, **changes):
    config = dict(index=3, field="prompt", value="Always check approval.", budget=1.0, approve=True)
    return causes.Study(recording=rid, change={**config, **changes})


def test_paired_calls_and_route_changes(saved):
    rid, caller, calls, replies = saved
    replies.extend([action("handoff", "Finance"), journey[3]] * 3)
    replies[-1] = action("handoff", "Fraud")
    result = causes.compare(replay(rid), caller)
    assert len(calls) == 6
    assert result["reserved"] == pytest.approx(0.06)
    assert [p["test"]["status"] for p in result["pairs"]] == ["Refunded", "Refunded", "Unknown"]
    for control, test in zip(calls[::2], calls[1::2], strict=True):
        assert control[0][1] == test[0][1] and control[1] == test[1]
        assert "Always check approval." in test[0][0]["content"]


@pytest.mark.parametrize(
    "change",
    [
        {"budget": 0.0000001},
        {"approve": False},
        {"value": "Manager"},
        {"index": 8},
        {"field": "model", "value": "sandbox/test"},
    ],
)
def test_require_approval_capacity_and_changed_variable(saved, change):
    rid, caller, calls, _ = saved
    with pytest.raises(HTTPException):
        causes.compare(replay(rid, **change), caller)
    assert not calls
