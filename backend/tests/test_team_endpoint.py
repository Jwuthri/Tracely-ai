import json

import httpx
from pydantic import SecretStr
from test_agent_team import body, events, journey, setup as setup

from tracely.services import team_endpoint as api


def test_sandbox_scope_and_cap(setup, monkeypatch):
    _, run, calls, _ = setup
    request = body()
    request["team"]["Support"]["model"] = "sandbox/support"
    entry = dict(url="https://example.test/decision", token="test", max_usd=0.4)

    def configure(project):
        monkeypatch.setattr(
            api.settings, "team_sandboxes", SecretStr(json.dumps({project: {"support": entry}}))
        )

    sent = []

    def stream(method, url, **kwargs):
        assert method == "POST" and str(url) == entry["url"]
        assert not kwargs["follow_redirects"] and kwargs["json"]["simulation"]
        assert kwargs["json"]["role"] == "Support" and kwargs["json"]["max_usd"] == 0.4
        sent.append(kwargs)
        from contextlib import nullcontext

        return nullcontext(httpx.Response(200, json=journey[0], request=httpx.Request(method, url)))

    monkeypatch.setattr(api, "assert_public_url", lambda url: None)
    monkeypatch.setattr(api.httpx, "stream", stream)
    configure("foreign")
    assert "Support" in events(run(request))[-1]["status"]
    configure("test")
    assert events(run(dict(request, budget=0.3)))[-1]["status"] == "Budget reached"
    assert not sent and not calls
    result = events(run(request))
    assert result[0]["reserved"] == 0.4 and len(sent) == 1
    assert result[0]["event"]["choice"]["tool"] == "handoff"
