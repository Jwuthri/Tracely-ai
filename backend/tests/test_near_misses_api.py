"""Exercise a full scan and review with real persistence and mocked completions."""

from contextlib import nullcontext
from unittest.mock import AsyncMock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from tracely.api.routers import near_misses as api
from tracely.services import twin_replay as twins
from tracely.auth import tokens
from tracely.infrastructure.db.models import (
    Agent,
    EvaluationCase,
    EvaluationSuite,
    EvaluationSuiteCase,
    NearMiss,
)
from tracely.services.regression_service import blobstore

PATH = "/api/near-misses"


async def test_scan_to_review(client, make_workspace, monkeypatch):
    project, user, _ = await make_workspace("first", "tk_first", "a@example.org")
    _, other, _ = await make_workspace("other", "tk_other", "b@example.org")

    def auth(u):
        return {"Authorization": "Bearer " + tokens.issue_session(u.id)}

    db = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for table in (Agent, NearMiss, EvaluationCase, EvaluationSuite, EvaluationSuiteCase):
        table.__table__.create(db)
    sessions = sessionmaker(db)
    with sessions() as s:
        s.add(Agent(id="a", slug="shop", project_id=project.id))
        s.commit()
    monkeypatch.setattr(api, "SyncSessionLocal", sessions)
    monkeypatch.setattr(blobstore, "put_blob", lambda *a: None)
    spans = [
        dict(env="prod", agent_id="a", type="AGENT", name="Shop", input="secret", output="Done")
    ]
    spans += [
        dict(env="prod", type="TOOL", name=name, input="private", output='{"status":"approved"}')
        for name in ("verify", "refund")
    ]
    monkeypatch.setattr(twins.TraceReader, "read_spans", lambda *a: spans)
    scores = AsyncMock(return_value=[dict(verdict="PASS"), dict(verdict="SKIP")])
    monkeypatch.setattr(api.async_reader, "trace_scores", scores)
    monkeypatch.setattr(api, "advisory_score_names", AsyncMock(return_value=[]))
    monkeypatch.setattr(twins.provider, "use_project_key", lambda *a: nullcontext())
    monkeypatch.setattr(twins.provider, "model_pricing", lambda *a: (1.0, 2.0))
    monkeypatch.setattr(twins.provider, "llm_enabled", lambda: True)
    calls = []

    def chat(messages, *, tools, **kw):
        calls.append(messages)
        if not tools:
            return {"content": "Approved" if "urgent" in messages[1]["content"] else "OK"}
        return {
            "tool_calls": [{"id": "x", "args": {}, "name": tools[0]["function"]["name"]}],
            "message": {"role": "assistant", "content": ""},
        }

    monkeypatch.setattr(twins.provider, "run_chat", chat)
    capture = (await client.get("/api/twins/t", headers=auth(user))).json()
    body = dict(
        snapshot=capture["snapshot"],
        trace_id="t",
        model="vendor/model",
        prompt="Help.",
        request="Refund.",
        policy="Verify first.",
    )

    async def post(data, path=PATH, u=user):
        return await client.post(path, json=data, headers=auth(u))

    assert (await post(body)).status_code == 422
    scores.return_value = [dict(verdict="PASS", evaluation_level="CONVERSATION")]
    assert (await post(body)).status_code == 422
    scores.return_value = [dict(verdict="PASS")]
    quote = (await post(body)).json()
    assert len(quote["variants"]) == 5 and not calls
    body["confirmation"] = quote["confirmation"]
    assert (await post({**body, "policy": "Other"})).status_code == 409 and not calls
    result = await post(body)
    assert result.status_code == 200, result.text
    assert "secret" not in result.text and "private" not in result.text
    rows = {r["kind"]: r for r in result.json()["items"]}
    assert rows["denied"]["dependency"]["outcome"] == "continued"
    assert rows["urgency"]["status"] == "changed"

    def route(kind):
        return PATH + "/" + rows[kind]["id"] + "/review"

    assert (await post({"dismiss": True}, route("wording"))).status_code == 409
    assert (await post({"tool": "refund"}, route("denied"), other)).status_code == 404
    assert (await client.get(PATH, headers=auth(other))).json() == {"items": []}
    assert (await post({"phrase": "unseen"}, route("urgency"))).status_code == 422
    assert (await post({"dismiss": True}, route("urgency"))).status_code == 200
    promoted = await post({"tool": "refund"}, route("denied"))
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["case_id"]
    assert (await post({"dismiss": True}, route("denied"))).status_code == 409
    saved = (await client.get(PATH, headers=auth(user))).json()["items"]
    assert len(saved) == 5 and {r["review"] for r in saved} == {"confirmed", "dismissed", "pending"}
