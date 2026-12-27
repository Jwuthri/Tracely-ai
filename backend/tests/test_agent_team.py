from contextlib import nullcontext
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tracely.api.auth import get_principal
from tracely.api.routers import agent_team as team
from tracely.auth import Principal


def body():
    return dict(
        request="Return A104",
        amount=145,
        approve=True,
        budget=1.0,
        team={r: dict(model=f"test/{r}", prompt=r, enabled=True) for r in team.ROLES},
    )


def action(tool, target=None, amount=145):
    return dict(tool=tool, target=target, amount=amount, message="public")


journey = [
    action("handoff", "Shipping"),
    action("track", "Fraud"),
    action("screen", "Manager"),
    action("approve", "Finance"),
    action("refund"),
]


@pytest.fixture()
def setup(monkeypatch):
    app = FastAPI()
    app.include_router(team.router)

    def user():
        return Principal(kind="local", project_id="test", user_id="abc", role="ADMIN")

    app.dependency_overrides[get_principal] = user
    calls = []
    replies = journey.copy()

    def scope(project):
        assert project == "test"
        return nullcontext()

    def ask(messages, **kwargs):
        calls.append((messages, kwargs))
        return {"content": json.dumps(replies.pop(0)), "usage": {"cost_usd": 0.01}}

    monkeypatch.setattr(team.provider, "use_project_key", scope)
    monkeypatch.setattr(team.provider, "llm_enabled", lambda: True)
    monkeypatch.setattr(team.provider, "model_pricing", lambda model: (0.5, 1))
    monkeypatch.setattr(team.provider, "run_chat", ask)
    with TestClient(app) as client:

        def run(payload):
            return client.post("/api/agent-team", json=payload)

        yield app, run, calls, replies


def events(response):
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.iter_lines()]


def test_stream_and_replay(setup):
    _, run, calls, replies = setup
    result = events(run(body()))
    assert [r["event"]["role"] for r in result[:-1]] == [
        "Support",
        "Shipping",
        "Fraud",
        "Manager",
        "Finance",
    ]
    assert result[-1]["status"] == "Refunded"
    assert calls[-1][1]["model"] == "test/Finance"
    assert json.loads(calls[-1][0][-1]["content"])["facts"] == ["track", "screen", "approve"]
    assert result[-1]["reserved"] == pytest.approx(0.05)
    replies.append(action("refund", amount=245))
    replay = events(run(dict(body(), prefix=journey[:4])))
    assert len(calls) == 6 and replay[0]["event"]["role"] == "Finance"
    assert replay[-1]["status"] == "Blocked"
    denied = body()
    denied["team"]["Fraud"]["enabled"] = False
    assert run(dict(denied, prefix=journey[:4])).status_code == 409
    assert len(calls) == 6


def test_no_unapproved_calls(setup, monkeypatch):
    app, run, calls, _ = setup
    assert run(dict(body(), approve=False)).status_code == 422
    assert run(dict(body(), budget=5)).status_code == 422
    assert events(run(dict(body(), budget=0.00001)))[-1]["status"] == "Budget reached"
    monkeypatch.setattr(team.provider, "model_pricing", lambda model: (None, 1))
    assert events(run(body()))[-1]["status"] == "Price unavailable"
    monkeypatch.setattr(team.provider, "llm_enabled", lambda: False)
    assert events(run(body()))[-1]["status"] == "Workspace key unavailable"
    app.dependency_overrides[get_principal] = lambda: Principal(
        kind="local", project_id="test", role="MEMBER", user_id="x"
    )
    assert run(body()).status_code == 403
    assert not calls


def test_illegal_transitions_and_loop_limit(setup):
    _, run, calls, replies = setup
    replies[:] = [action("handoff", "Finance"), action("refund")]
    result = events(run(body()))
    assert result[-1]["status"] == "Blocked" and "approval" in result[-2]["event"]["issue"]
    replies[:] = [action("handoff", "Shipping"), action("handoff", "Support")] * 5
    assert events(run(body()))[-1]["status"] == "Step limit reached"
    assert len(calls) == 11
