import hashlib
import json
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from tracely.api.routers import tool_contracts as api
from tracely.domain.audit.tool_contracts import compare


def mcp(kind="number", **extra):
    return json.dumps(
        {
            "result": {
                "tools": [
                    {
                        "name": "refund",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"amount": {"type": kind}, **extra},
                        },
                    }
                ]
            }
        }
    )


def test_mcp():
    assert compare(mcp(), mcp())["changes"] == []
    optional = compare(mcp(), mcp(currency={"type": "string"}))
    assert not optional["blocking"]
    assert optional["changes"][0]["details"] == ["currency added (optional)"]
    assert compare(mcp(), mcp("string"))["blocking"]
    modified = json.loads(mcp())
    modified["result"]["tools"][0]["annotations"] = {"readOnlyHint": False}
    assert compare(mcp(), json.dumps(modified))["blocking"]


def test_openapi():
    def spec(scopes, params):
        return json.dumps(
            {
                "security": [{"oauth": scopes}],
                "paths": {"/payments": {"post": {"operationId": "refund", "parameters": params}}},
            }
        )

    old = spec(["read"], [])
    new = spec(
        ["read", "write"],
        [{"in": "query", "name": "approval", "required": True, "schema": {"type": "string"}}],
    )
    result = compare(old, new)
    assert result["blocking"]
    assert result["changes"][0]["details"] == [
        "Permissions or write rules changed",
        "approval now required",
    ]


def test_studio():
    tool = {"name": "test", "parameters": {"type": "object"}}
    baseline = json.dumps({"tools": [tool], "rules": {"test": {"allow": True}}})
    candidate = json.dumps({"tools": [tool], "rules": {"test": {"allow": False}}})
    assert compare(baseline, candidate)["blocking"]
    assert compare(mcp(), baseline)["changes"][0]["removed"]


@pytest.mark.parametrize(
    "bad",
    [
        '{"paths":{}}',
        '{"tools":[]}',
        '{"$ref":"secret"}',
        '{"name":"a","name":"b","parameters":{}}',
        mcp("unknown"),
    ],
)
async def test_invalid(bad):
    with pytest.raises(HTTPException) as exc:
        await api.review(api.Review(baseline=mcp(), candidate=bad), project="p")
    assert exc.value.status_code == 422


async def test_impact(monkeypatch):
    traces = AsyncMock(
        return_value=[{"trace_id": "a", "agent_id": "1"}, {"trace_id": "b", "agent_id": "2"}]
    )
    monkeypatch.setattr(api.async_reader, "traces_overview", traces)
    monkeypatch.setattr(api, "advisory_score_names", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        api, "names", lambda project, ids: {"1": "payments"} if project == "p" else {}
    )
    digest = hashlib.md5(b"refund", usedforsecurity=False).hexdigest()
    signals = AsyncMock(return_value=[{"trace_id": k, "tool_set": [digest]} for k in "abc"])
    monkeypatch.setattr(api, "signals", signals)
    body = api.Review(baseline=mcp(), candidate=mcp("string"))
    await api.review(body, project="p")
    traces.assert_not_called()
    body.telemetry = True
    report = await api.review(body, project="p")
    traces.assert_awaited_once_with("p", 500, [])
    signals.assert_awaited_once_with("p", ["a", "b"])
    assert report["scanned"] == 1
    assert report["changes"][0]["agents"] == [{"agent": "payments", "traces": 1}]
