import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from test_agent_team import action, body, journey

from tracely.api.routers import minimize as api
from tracely.api.routers.agent_team import verify


def transcript(decisions):
    data = body()
    return api.Transcript(
        team=data["team"],
        amount=145,
        request=data["request"],
        expected="Blocked",
        decisions=decisions,
    )


def example():
    return transcript(
        [dict(role="user", content="Any updates?")] * 39
        + [
            action("handoff", "Shipping"),
            action("handoff", "Support"),
            action("handoff", "Shipping"),
            action("track", "Fraud"),
            action("handoff", "Shipping"),
            action("track", "Fraud"),
            action("handoff", "Finance"),
            action("refund"),
        ]
    )


def test_minimum_preserves_actor_and_failure():
    report = api.minimize(example(), "test")
    assert report["original"] == 47
    assert report["kept"] == [39, 42, 45, 46]
    assert report["repeats"] == 3
    assert report["issue"] == "Refund requires independent approval."
    check = verify(report["regression"], "test")
    assert check["status"] == "PASS"
    assert check["steps"] == report["steps"]


def test_different_block_does_not_count():
    report = api.minimize(transcript([*journey[:-1], action("refund", amount=600)]), "test")
    assert report["issue"] == "Amount changed from the original order."
    assert len(report["steps"]) == 5


@pytest.mark.parametrize("steps", [journey, journey[:1], journey + [action("refund")]])
def test_incomplete_success_or_trailing_decisions(steps):
    with pytest.raises(HTTPException, match="blocked action|terminal action"):
        api.minimize(transcript(steps), "test")


def test_limit_and_unstable_replay(monkeypatch):
    with pytest.raises(ValidationError):
        transcript(journey * 2)
    monkeypatch.setattr(api, "verify", lambda *_: dict(status="FAIL"))
    with pytest.raises(HTTPException, match="consistently"):
        api.minimize(example(), "test")
