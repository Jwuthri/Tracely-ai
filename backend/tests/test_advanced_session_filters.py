"""Conversation filtering and count use identical structured criteria."""

from unittest.mock import AsyncMock

import pytest

from tracely.api.routers import sessions
from tracely.domain.evaluation.verdict import trace_grade


@pytest.fixture
async def auth(client):
    response = await client.post(
        "/auth/register", json={"email": "reader@example.test", "password": "hunter2-pw"}
    )
    return {"Authorization": "Bearer " + response.json()["token"]}


async def test_advanced_filters_reach_list_and_count(client, auth, monkeypatch):
    monkeypatch.setattr(sessions, "advisory_score_names", AsyncMock(return_value=[]))
    listing = AsyncMock(side_effect=[[], 0])
    monkeypatch.setattr(sessions.async_reader, "sessions_overview", listing)
    monkeypatch.setattr(
        sessions.async_reader, "conversation_scores_by_thread", AsyncMock(return_value={})
    )
    params = dict(
        model="model/a",
        meta_key="store",
        meta_value="009",
        min_latency_ms=1200,
        min_cost_usd=0,
        max_cost_usd=0.005,
        grade="ERROR",
    )
    for suffix in ("", "/count"):
        response = await client.get("/api/sessions" + suffix, params=params, headers=auth)
        assert response.status_code == 200, response.text
        assert listing.await_args.kwargs["filters"].model_dump(exclude_none=True) == params


async def test_invalid_filters_rejected(client, auth, monkeypatch):
    listing = AsyncMock(return_value=0)
    monkeypatch.setattr(sessions.async_reader, "sessions_overview", listing)
    for params in [
        dict(model="x" * 257),
        dict(meta_value="abc"),
        dict(min_latency_ms=-1),
        dict(min_cost_usd=1, max_cost_usd=0),
        dict(max_cost_usd="NaN"),
        dict(grade="random"),
    ]:
        response = await client.get("/api/sessions/count", params=params, headers=auth)
        assert response.status_code == 422, params
    listing.assert_not_awaited()


def test_display_grade_respects_coverage_and_advisory_scores():
    scores = [{"name": "style", "verdict": "FAIL"}]
    assert trace_grade(scores, ["style"]) == "UNGRADED"
    for verdict, expected in [
        ("PASS", "PASS"),
        ("NOT_RUN", "PASS"),
        ("SKIP", "UNGRADED"),
        ("ERROR", "ERROR"),
        ("FAIL", "FAIL"),
    ]:
        scores.append({"name": verdict, "verdict": verdict})
        assert trace_grade(scores, ["style"]) == expected
