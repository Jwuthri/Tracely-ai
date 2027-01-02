"""Real assistant loop with stubbed external HTTP, including a signed OAuth identity."""

import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy.orm import sessionmaker
from test_assistant import db as db

from tracely.auth import tokens
from tracely.config import settings
from tracely.infrastructure.db.chatgpt import ChatGPTConnection
from tracely.infrastructure.llm import chatgpt_plan as plan, interactive, provider
from tracely.services import assistant_service as svc


@pytest.fixture
def store(db, monkeypatch):
    ChatGPTConnection.__table__.create(db)
    factory = sessionmaker(db)
    monkeypatch.setattr(plan, "SyncSessionLocal", factory)
    for k, v in dict(
        auth_mode="local",
        require_project_llm_key=False,
        allow_public_signup=False,
        secrets_encryption_key="test" * 10,
        chatgpt_plan_enabled=True,
        local_model_base_url="http://127.0.0.1:11434/v1",
        local_model_api_key="local-only",
    ).items():
        monkeypatch.setattr(settings, k, v)
    return factory


def login(project="p", user="u"):
    return {
        k: v[0] for k, v in parse_qs(urlsplit(plan.begin(project, user, 3000, True)).query).items()
    }


async def test_personal_oauth(client, make_workspace, store, monkeypatch):
    p, u, _ = await make_workspace("auth", "tk_machine", "user@x.test")
    headers = {"Authorization": "Bearer " + tokens.issue_session(u.id)}
    endpoint = "/api/model-providers"
    body = {"port": 3000, "localhost": True}
    machine = await client.post(
        endpoint + "/connect", headers={"Authorization": "Bearer tk_machine"}, json=body
    )
    assert machine.status_code == 403
    response = await client.post(endpoint + "/connect", headers=headers, json=body)
    assert response.status_code == 200
    params = {k: v[0] for k, v in parse_qs(urlsplit(response.json()["url"]).query).items()}
    assert params["client_id"] == plan.DYNAMIC and params["agent_name_hint"] == "Tracely"
    assert params["redirect_uri"] == "http://127.0.0.1:3000/api/model-providers/callback"
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))

    def jwks(url, **kw):
        assert url == plan.ISSUER + "/.well-known/jwks.json"
        return httpx.Response(
            200, request=httpx.Request("GET", url), json={"keys": [dict(public, kid="known")]}
        )

    monkeypatch.setattr(plan.httpx, "get", jwks)
    claims = dict(
        iss=plan.ISSUER,
        sub="account",
        email="me@example.org",
        aud="issued",
        exp=int(time.time() + 600),
        nonce=params["nonce"],
    )

    def post(url, data, **kw):
        assert data["client_id"] == "issued"
        if url.endswith("/revoke"):
            assert data["token"] == "rotated"
            return httpx.Response(200)
        assert url == plan.TOKEN and data["resource"] == plan.RESOURCE
        if data["grant_type"] == "authorization_code":
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest())
                .decode()
                .rstrip("=")
            )
            assert (
                challenge == params["code_challenge"]
                and data["redirect_uri"] == params["redirect_uri"]
            )
            payload = dict(
                id_token=jwt.encode(claims, key, algorithm="RS256", headers={"kid": "known"}),
                scope=params["scope"],
                refresh_token="renew",
                access_token="access-secret",
                expires_in=10,
            )
        else:
            assert data["refresh_token"] == "renew" and "scope" not in data
            payload = dict(access_token="updated", refresh_token="rotated", expires_in=3600)
        return httpx.Response(200, json=payload, request=httpx.Request("POST", url))

    monkeypatch.setattr(plan.httpx, "post", post)
    payload = dict(code="code", state=params["state"], client_id="issued")
    with pytest.raises(plan.ConnectionError):
        plan.finish(p.id, "other", **payload)
    res = await client.post(endpoint + "/callback", headers=headers, json=payload)
    assert res.status_code == 200, res.text
    assert (
        await client.post(endpoint + "/callback", headers=headers, json=payload)
    ).status_code == 409
    assert not plan.status("other", u.id)["connected"]
    with store() as s:
        row = s.get(ChatGPTConnection, (p.id, u.id))
        assert "access-secret" not in row.credentials and not row.pending
    status = await client.get(endpoint, headers=headers)
    assert (
        "access-secret" not in status.text and status.json()["chatgpt"]["email"] == "me@example.org"
    )
    assert plan.access(p.id, u.id) == "updated"
    assert (await client.delete(endpoint, headers=headers)).json() == {"revoked": True}
    with pytest.raises(plan.ConnectionError):
        plan.access(p.id, u.id)
    again = login(p.id, u.id)
    assert again["client_id"] == "issued" and "agent_name_hint" not in again
    assert again["ext_agent_host_id"] == params["ext_agent_host_id"]
    with pytest.raises(plan.ConnectionError):
        plan.finish(p.id, u.id, again["state"], "bad", "different")
    with pytest.raises(plan.ConnectionError):
        plan._identity(
            jwt.encode(claims, key, algorithm="RS256", headers={"kid": "known"}), "issued", "wrong"
        )
    with pytest.raises(plan.ConnectionError):
        plan._updated({}, dict(scope="openid", access_token="a", expires_in=100))


def test_hosted_and_dev_guards(store, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")
    assert not plan.enabled(None)
    monkeypatch.setattr(settings, "require_project_llm_key", True)
    assert not interactive.local_url()
    with pytest.raises(plan.ConnectionError):
        login()


@pytest.mark.parametrize("source", ["local", "chatgpt"])
async def test_assistant_uses_selected_model_and_read_tools_only(store, monkeypatch, source):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected workspace model or price lookup")

    for f in ("get_chat_model", "use_assistant_key", "estimate_cost_usd", "stream_agent"):
        monkeypatch.setattr(provider, f, forbidden)
    monkeypatch.setattr(plan, "access", lambda project, user: "personal-only")
    calls = []

    async def tool(**kwargs):
        return {"trace_id": "a", "status": "timeout"}

    orig = svc.assistant_tools.build_tools

    def tools(*args, **kwargs):
        ts = orig(*args, **kwargs)
        for t in ts:
            if t.name == "get_trace":
                t.coroutine = tool
        return ts

    monkeypatch.setattr(svc.assistant_tools, "build_tools", tools)

    def serve(r):
        chat = source == "chatgpt"
        assert r.url.host == ("api.openai.com" if chat else "127.0.0.1")
        assert r.headers["Authorization"] == "Bearer " + ("personal-only" if chat else "local-only")
        if r.method == "GET":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"slug": "m", "visibility": "list"},
                        {"slug": "hidden", "visibility": "hide"},
                    ],
                    "data": [{"id": "m"}],
                },
            )
        body = json.loads(r.content)
        assert body["model"] == "m" and "delete_case" not in str(body)
        calls.append(body)
        first = len(calls) == 1
        if not first:
            assert "timeout" in str(body)
        function = dict(name="get_trace", arguments='{"trace_id":"a"}')
        if chat:
            assert r.url.path == "/v1/responses" and body["stream"] and not body["store"]
            assert body["tools"][0]["type"] == "namespace"
            if not first:
                assert body["input"][1]["namespace"] == "tracely"
            assert "temperature" not in body and "messages" not in body
            item = (
                dict(type="function_call", call_id="one", **function)
                if first
                else dict(type="message", content=[dict(type="output_text", text="Timed out.")])
            )
            return httpx.Response(
                200,
                text="data: "
                + json.dumps(dict(type="response.completed", response=dict(output=[item])))
                + "\n\n",
            )
        assert r.url.path == "/v1/chat/completions"
        msg = (
            dict(tool_calls=[dict(id="one", type="function", function=function)])
            if first
            else dict(content="Timed out.")
        )
        return httpx.Response(200, json={"choices": [dict(message=msg, finish_reason="stop")]})

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(serve), **kw)
    )
    choice = interactive.Selection(provider=source, model="m")
    frames = [
        e
        async for e in svc.answer_stream(
            "p", "u", chat_id=None, message="inspect a", connection=choice
        )
    ]
    assert [e["type"] for e in frames] == ["tool", "tool_done", "delta", "done"]
    assert frames[-1]["reply"] == "Timed out."
    with store() as s:
        last = svc.repo.assistant_chat_get(s, "p", "u", frames[-1]["chat_id"]).messages[-1]
        assert last["provider"] == source and last["model"] == "m" and "cost_usd" not in last


@pytest.mark.parametrize(
    "event", ["response.failed", "response.incomplete", "response.output_text.delta"]
)
async def test_no_partial_answer(event):
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200, text="data: " + json.dumps(dict(type=event, delta="private")) + "\n"
        )
    )
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(plan.ConnectionError) as exc:
            await interactive._responses(client, plan.RESOURCE, {}, "m", "system", [], [])
        assert "private" not in str(exc.value)


def test_everyone_on_one_installation_shares_its_host_id(store):
    assert login("p", "u")["ext_agent_host_id"] == login("q", "v")["ext_agent_host_id"]


@pytest.mark.parametrize("source", ["local", "chatgpt"])
async def test_an_ingest_key_reaches_neither_provider(store, source):
    with pytest.raises(plan.ConnectionError):
        await interactive._endpoint("p", None, source)
