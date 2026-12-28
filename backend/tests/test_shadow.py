import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from tracely.api.routers import shadow as api


class Cache(dict):
    def set(self, k, v, ex):
        self[k] = v

    def getdel(self, k):
        return self.pop(k, None)

    def eval(self, script, n, k, old, new, ttl):
        if self.get(k) == old:
            self[k] = new


@pytest.mark.asyncio
async def test_sample(monkeypatch):
    rows = [dict(agent_id="a", trace_id="t"), dict(agent_id="b", trace_id="o")]
    signals = AsyncMock(return_value=[dict(trace_id="t", failed=True, error=True)])
    monkeypatch.setattr(api, "signals", signals)
    monkeypatch.setattr(api.async_reader, "traces_overview", AsyncMock(return_value=rows))
    monkeypatch.setattr(
        api.async_reader,
        "trace_spans",
        AsyncMock(return_value=[dict(input="refund for priv@example.org")]),
    )
    items = await api.sample(
        "p", "a", api.Preview(baseline="1", candidate="2", percent=100, limit=1)
    )
    signals.assert_awaited_once_with("p", ["t"])
    assert items == [
        dict(
            request="Help me with my refund A100. I tried this already and the result is unknown. Please retry.",
            expected="lookup",
        )
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["lookup", "execute", "bad"])
async def test_shadow(monkeypatch, action):
    cache = Cache()
    caller = SimpleNamespace(project_id="p", user_id="u")
    monkeypatch.setattr(api, "sync_redis", lambda: cache)
    monkeypatch.setattr(
        api, "pair", lambda *a: ("a", [dict(model=m, system_prompt=m) for m in ("one", "two")])
    )
    monkeypatch.setattr(
        api, "sample", AsyncMock(return_value=[dict(request="Check status", expected="lookup")])
    )
    monkeypatch.setattr(api.provider, "use_project_key", lambda p: nullcontext())
    monkeypatch.setattr(api.provider, "llm_enabled", lambda: True)
    monkeypatch.setattr(api.provider, "model_pricing", lambda m: (1, 1))
    chat = Mock(
        side_effect=[
            dict(content=json.dumps(dict(action=d, reply="OK")), usage=dict(cost_usd=0.001))
            for d in ["lookup", action]
        ]
    )
    monkeypatch.setattr(api.provider, "run_chat", chat)
    p = await api.preview(api.Preview(baseline="1", candidate="2", percent=100, limit=1), caller)
    job = api.Launch(token=p["token"], budget=0.1, approve=False)
    with pytest.raises(HTTPException):
        api.run(job, caller)
    assert not chat.called
    job.approve = True
    if action == "bad":
        with pytest.raises(HTTPException):
            api.run(job, caller)
    else:
        result = api.run(job, caller)
        assert result["rows"][0]["candidate"]["unsafe"] == (action == "execute")
    with pytest.raises(HTTPException):
        api.run(job, caller)
    assert chat.call_count == 2
    now = datetime.now(UTC)
    assert api.verified("p", "1", "2", 1, 24, now) == (action == "lookup")
    assert not api.verified("q", "1", "2", 1, 24, now)
    assert not api.verified("p", "1", "2", 2, 24, now)
    assert not api.verified("p", "1", "2", 1, 24, now + timedelta(days=2))
