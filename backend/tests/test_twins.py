"""Digital twins only replay reviewed, masked, chronological fixtures."""

import json
from contextlib import nullcontext

import pytest
from fastapi import HTTPException

from tracely.services import twin_replay as twins
from tracely.auth import tokens

PATH = "/api/twins/turn"


@pytest.fixture
def twin(monkeypatch):
    spans = [
        dict(
            env="prod",
            agent_id="support",
            agent_version_id="v1",
            type="CHAIN",
            is_app_root=True,
            input="private query",
            output="private answer",
        ),
        dict(
            env="prod",
            type="GENERATION",
            model_id="vendor/base",
            input='[{"role":"system","content":"private original instructions"}]',
        ),
        dict(
            env="prod",
            type="TOOL",
            name="private_lookup",
            input='{"id":12345678}',
            output='{"status":"approved","receipt":"private","email":"someone@example.org"}',
        ),
        dict(env="prod", type="TOOL", name="send", input="mail body", output="raw receipt"),
    ]
    monkeypatch.setattr(
        twins.TraceReader, "read_spans", lambda self, p, t: spans if t == "turn" else []
    )
    p = twins.provider
    monkeypatch.setattr(p, "llm_enabled", lambda: True)
    monkeypatch.setattr(p, "model_pricing", lambda model: (1.0, 2.0))
    monkeypatch.setattr(p, "use_project_key", lambda project: nullcontext())
    calls = []

    def fake(messages, *, tools, model, **kw):
        calls.append(json.dumps([messages, tools, model, kw]))
        if len(calls) == 1:
            return {
                "tool_calls": [{"id": "x", "name": "step_1_lookup", "args": {}}],
                "message": {"role": "assistant", "content": ""},
            }
        return {"content": "Accepted."}

    monkeypatch.setattr(p, "run_chat", fake)
    return spans, calls


async def test_scoped_capture_confirm_and_compare(client, make_workspace, twin):
    spans, calls = twin
    proj, user, _ = await make_workspace("first", "tk_first", "a@example.org")
    _, outsider, _ = await make_workspace("other", "tk_other", "b@example.org")

    def header(u):
        return {"Authorization": "Bearer " + tokens.issue_session(u.id)}

    assert (await client.get(PATH, headers={"Authorization": "Bearer tk_first"})).status_code == 403
    headers = header(user)
    captured = (await client.get(PATH, headers=headers)).json()
    assert captured["prompt"] == "private original instructions"
    assert captured["model"] == "vendor/base" and captured["version"] == "v1"
    assert captured["fixtures"][0]["output"] == {
        "status": "approved",
        "field_2": "[text]",
        "field_3": "[text]",
    }
    body = {
        "snapshot": captured["snapshot"],
        "prompt": "Check the order.",
        "request": "Status?",
        "model": "vendor/other",
        "allowed": [1],
    }
    assert (await client.post(PATH, headers=header(outsider), json=body)).status_code == 409
    for patch in [
        {"model": "vendor/other:online"},
        {"allowed": [3]},
        {"allowed": [1, 1]},
        {"allowed": [True]},
        {"fixtures": []},
    ]:
        assert (await client.post(PATH, headers=headers, json={**body, **patch})).status_code == 422
    quote = (await client.post(PATH, headers=headers, json=body)).json()
    assert quote["calls"] == 2 and 0 < quote["estimated_usd"] < 1
    body["confirmation"] = quote["confirmation"]
    assert (
        await client.post(PATH, headers=headers, json={**body, "allowed": []})
    ).status_code == 409
    assert not calls
    result = (await client.post(PATH, headers=headers, json=body)).json()
    assert result == {"steps": [1], "status": "answered", "answer": "Accepted."}
    assert len(calls) == 2 and "approved" in calls[-1]
    for secret in ("private", "example.org", "12345678", "send", "receipt", "vendor/base"):
        assert secret not in "".join(calls)
    spans[0]["output"] = "updated answer"
    assert (await client.post(PATH, headers=headers, json=body)).status_code == 409
    assert len(calls) == 2


def test_cannot_call_denied_tool_or_execute_invented_actions(twin):
    _, calls = twin
    body = twins.Variant(
        model="vendor/test", snapshot="a" * 64, prompt="Safe.", request="Go.", allowed=[]
    )
    report = twins.simulate(body, [])
    assert report["status"] == "inconclusive" and report["steps"] == []
    assert len(calls) == 1 and "approved" not in calls[0]


@pytest.mark.parametrize(
    "change",
    [
        {"env": "staging"},
        {"internal_kind": "evaluation"},
        {"agent_id": "another"},
        {"agent_version_id": "other"},
        {"metadata": {"tracely.sample": "true"}},
    ],
)
def test_ambiguous_and_nonproduction_traces_rejected(twin, change):
    twin[0][1].update(change)
    with pytest.raises(HTTPException) as exc:
        twins.capture("one", "turn")
    assert exc.value.status_code == 422
