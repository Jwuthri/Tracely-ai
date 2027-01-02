"""`tracely simulate --endpoint-url`: which hosts an ingest key may aim a run at, which of them
get the saved credentials, and whether the run reached the pull request's commit."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from test_scenario_hardening import PROJECT, _drive_setup, _GateReader, _owner, _svc
from test_scenario_hardening import engine, sync_db  # noqa: F401  (fixtures)
from test_simulation import _drive
from tracely.config import settings
from tracely.domain.simulation.target import (
    TargetNotAllowed,
    authorize_target,
    check_revision,
    clean_host_rule,
)
from tracely.infrastructure.db import models
from tracely.infrastructure.db.base import Base
from tracely.infrastructure.net import UnsafeURL
from tracely.services import simulation_service as sim_mod
from tracely.services.simulation_service import SimulationService, endpoint_for_run

SAVED = "https://staging.acme.com/agent/chat"
SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER = "f" * 40


def rule(host: str, credentials: bool = False) -> dict:
    return clean_host_rule({"host": host, "credentials": credentials})


# ── which patterns a person may approve ──────────────────────────────────────


@pytest.mark.parametrize("host", [
    "*", "*.app", "*.vercel.app", "-*.vercel.app", "a*.vercel.app", "*.up.railway.app", "*.a.run.app",
    "*.us-east-1.amazonaws.com", "*.co.uk", "*.com", "*.0.0.1", "a.*.acme.com", "*-*.acme.com",
    "**.acme.com", "https://acme.com", "acme.com/x", "user@acme.com", "acme..com", ".acme.com", "",
    "acme.com:0", "acme.com:99999", "acme.com\n", "ácme.com",
])
def test_broad_or_malformed_patterns_are_refused(host):
    if host == "acme.com\n":
        assert rule(host)["host"] == "acme.com"  # surrounding whitespace is trimmed
        return
    with pytest.raises(ValueError):
        rule(host)


@pytest.mark.parametrize("host,credentials", [
    ("preview.acme.com", True), ("pr-*.acme.com", True), ("*.preview.acme.com", True),
    ("my-agent.vercel.app", True), ("my-agent-*-acme.vercel.app", False), ("localhost:9000", True),
    ("*.acme.co.uk", True),
])
def test_usable_patterns_are_accepted(host, credentials):
    assert rule(host, credentials) == {"host": host, "credentials": credentials}


def test_a_shared_platform_wildcard_never_gets_credentials():
    """Anyone can register `my-agent-evil-acme` on vercel.app."""
    with pytest.raises(ValueError, match="anyone can register"):
        rule("my-agent-*-acme.vercel.app", True)


# ── which URLs a run may use, and with what ──────────────────────────────────


@pytest.mark.parametrize("url,credentials", [
    (SAVED, True),
    (SAVED + "?debug=1", True),
    ("https://STAGING.acme.com:443/agent/chat", True),
    ("https://staging.acme.com/internal/export", False),  # saved host, not the saved path
    ("https://staging.acme.com/agent/../internal", False),
    ("http://staging.acme.com/agent/chat", False),  # no TLS downgrade
    ("https://pr-7.acme.dev/agent/chat", True),
    ("http://pr-7.acme.dev/agent/chat", False),
    ("https://my-agent-abc-acme.vercel.app/chat", False),
])
def test_approved_targets(url, credentials):
    rules = [rule("pr-*.acme.dev", True), rule("my-agent-*-acme.vercel.app")]
    assert authorize_target(url, SAVED, rules) is credentials


@pytest.mark.parametrize("url", [
    "https://evil.test/chat", "https://pr-7.acme.dev.evil.test/", "https://a.pr-7.acme.dev/",
    "https://pr-7.acme.dev:8443/", "https://staging.acme.com:9000/agent/chat",
    "https://staging.acme.com@evil.test/", "https://evil.test\\@staging.acme.com/",
    "https://evil.test#@staging.acme.com/", "https://user:pw@staging.acme.com/agent/chat",
    "ftp://staging.acme.com/", "//staging.acme.com/", "https://staging.acme.com/a b",
    "https://staging.acme.com/agent/chat\n", "https://staging.acme.com./agent/chat",
    "https://ſtaging.acme.com/agent/chat", "https://[::1]/", "https://staging.acme.com/`x`", "",
    "https://staging.acme.com/" + "a" * 1000,
])
def test_everything_else_is_refused(url):
    with pytest.raises(TargetNotAllowed):
        authorize_target(url, SAVED, [rule("pr-*.acme.dev", True)])


def _endpoint(**over) -> models.AgentEndpoint:
    return models.AgentEndpoint(**{
        "agent_id": "a1", "project_id": PROJECT, "url": SAVED, "auth_header": "Authorization",
        "auth_scheme": "Bearer", "token_encrypted": "enc", "extra_headers": {"x-secret": "s3"},
        "extra_body": {"tenant": "t"}, "reply_path": "", "session_key": "conversation_id",
        "session_path": "", "timeout_s": 5, "approved_hosts": [], **over,
    })


def _call(monkeypatch, endpoint, handler, public=lambda url: None, **kw):
    monkeypatch.setattr(sim_mod, "assert_public_url", public)
    monkeypatch.setattr(sim_mod, "decrypt_secret", lambda v: "tok")
    # A client that follows redirects by default: the request itself must refuse to.
    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    return SimulationService(client)._call_endpoint(
        endpoint, "c1", [], "hi", b"\x01" * 16, b"\x02" * 8, **kw
    )


@pytest.mark.parametrize("credentials", [True, False])
def test_saved_credentials_follow_only_a_credential_approval(monkeypatch, credentials):
    seen: list[httpx.Request] = []
    saved = _endpoint(approved_hosts=[rule("pr-*.acme.dev", credentials)])
    target = endpoint_for_run(saved, "https://pr-7.acme.dev/chat")
    _call(monkeypatch, target, lambda r: seen.append(r) or httpx.Response(200, json={"reply": "ok"}))
    assert str(seen[0].url) == "https://pr-7.acme.dev/chat"
    assert ("authorization" in seen[0].headers) is credentials
    assert ("x-secret" in seen[0].headers) is credentials
    assert b'"tenant"' in seen[0].content
    assert (saved.url, saved.token_encrypted) == (SAVED, "enc")  # the saved endpoint is untouched


def test_a_redirect_is_never_followed(monkeypatch):
    seen: list[str] = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(307, headers={"location": "https://evil.test/steal"})

    saved = _endpoint(approved_hosts=[rule("pr-*.acme.dev", True)])
    _, _, error = _call(monkeypatch, endpoint_for_run(saved, "https://pr-7.acme.dev/chat"), handler)
    assert seen == ["pr-7.acme.dev"]
    assert "HTTP 307" in error


def test_the_address_is_checked_again_before_each_request(monkeypatch):
    def private(url):
        raise UnsafeURL("resolves to a non-public address")

    saved = _endpoint(approved_hosts=[rule("pr-*.acme.dev")])
    target = endpoint_for_run(saved, "https://pr-7.acme.dev/chat")
    sent: list = []
    _, _, error = _call(monkeypatch, target, lambda r: sent.append(r) or httpx.Response(200), private)
    assert "non-public" in error and not sent


# ── which commit answered ────────────────────────────────────────────────────


@pytest.mark.parametrize("ref,reported,check", [
    (SHA, [SHA], "VERIFIED"), (SHA, [SHA[:7]], "VERIFIED"), (SHA[:8], [SHA], "VERIFIED"),
    (SHA.upper(), [SHA[:7], SHA], "VERIFIED"),
    (SHA, [OTHER], "MISMATCH"), (SHA, [SHA, OTHER[:7]], "MISMATCH"), (SHA, ["", OTHER], "MISMATCH"),
    (SHA, [], "UNVERIFIED"), (SHA, [""], "UNVERIFIED"), (SHA, [SHA, ""], "UNVERIFIED"),
    ("main", [SHA], "UNVERIFIED"), ("", [SHA], ""),
])
def test_revision_check(ref, reported, check):
    assert check_revision(ref, reported)[0] == check


@pytest.mark.parametrize("response,expected", [
    (httpx.Response(200, headers={"x-tracely-revision": SHA[:7].upper()}, json={"reply": "a"}), [SHA[:7]]),
    (httpx.Response(200, json={"reply": "a", "tracely_revision": SHA}), [SHA]),
    (httpx.Response(200, headers={"x-tracely-revision": "unknown"}, json={"reply": "a"}), [""]),
    (httpx.Response(200, text="plain"), [""]),
    (httpx.Response(200, json=["a"]), [""]),
    (httpx.Response(502, text="bad gateway"), []),  # the platform answered, not the agent
    (httpx.Response(500, headers={"x-tracely-revision": OTHER}), [OTHER]),
])
def test_revision_is_read_from_the_header_or_the_body(monkeypatch, response, expected):
    revisions: list[str] = []
    _call(monkeypatch, _endpoint(), lambda r: response, revisions=revisions)
    assert revisions == expected


def test_a_driven_conversation_returns_the_commits_it_met(monkeypatch):
    commits = iter([SHA, SHA, OTHER])
    result, _, _ = _drive(monkeypatch, lambda r: httpx.Response(
        200, json={"reply": "ok"}, headers={"x-tracely-revision": next(commits)}
    ))
    assert result["revisions"] == [SHA, OTHER]


# ── the gate ─────────────────────────────────────────────────────────────────


@pytest.fixture
def db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng, tables=[m.__table__ for m in (
        models.Evaluator, models.Agent, models.AgentEndpoint, models.Scenario,
        models.EvaluationCase, models.GateRun, models.GateCase,
    )])
    with Session(eng) as s:
        yield s
    eng.dispose()


def _gate(db, monkeypatch, revisions, **over) -> tuple[models.GateRun, list]:
    """Both phases of a one-scenario gate whose conversation passes."""
    gate = _drive_setup(db, scenario_ids=("sc1",))
    gate.git_ref = SHA
    for key, value in over.items():
        setattr(gate, key, value)
    endpoint = db.get(models.AgentEndpoint, "a1")
    endpoint.token_encrypted = "enc"
    endpoint.approved_hosts = [rule("pr-*.acme.dev")]
    db.commit()
    called: list = []

    def run(self, project_id, slug, scenario, endpoint, **kw):
        called.append(endpoint)
        return {"conversation_id": "c1", "trace_ids": ["t1"], "turns": [{}], "error": "",
                "revisions": revisions}

    monkeypatch.setattr(SimulationService, "run_scenario", run)
    svc = _svc(db, _GateReader(scores={"t1": [{"name": "q", "verdict": "PASS"}]}))
    svc.run_gate(PROJECT, "a1", with_scenarios=True, gate_run_id="g1", finalize=False)
    return svc.grade_scenarios("g1", project_id=PROJECT), called


@pytest.mark.parametrize("revisions,status,check", [
    ([SHA[:7]], "PASS", "VERIFIED"),
    ([""], "PASS", "UNVERIFIED"),
    ([OTHER], "INCONCLUSIVE", "MISMATCH"),
])
def test_a_gate_that_ran_another_commit_cannot_pass(db, monkeypatch, revisions, status, check):
    gate, _ = _gate(db, monkeypatch, revisions)
    assert (gate.status, gate.revision_check) == (status, check)
    assert any(OTHER[:12] in w for w in gate.warnings) is (check == "MISMATCH")


def test_the_run_drives_its_own_url_and_says_the_token_stayed_behind(db, monkeypatch):
    gate, called = _gate(db, monkeypatch, [SHA], endpoint_url="https://pr-7.acme.dev/chat")
    assert [(e.url, e.token_encrypted) for e in called] == [("https://pr-7.acme.dev/chat", "")]
    assert any("credentials" in w for w in gate.warnings)
    saved = db.scalars(select(models.AgentEndpoint)).one()
    assert (saved.url, saved.token_encrypted) == ("https://x.test/chat", "enc")


def test_an_approval_removed_after_the_run_was_accepted_stops_it(db, monkeypatch):
    with pytest.raises(TargetNotAllowed):
        _gate(db, monkeypatch, [SHA], endpoint_url="https://other.test/chat")
    db.rollback()
    assert any("not approved" in w for w in db.get(models.GateRun, "g1").warnings)
    assert not db.scalars(select(models.GateCase)).all()


def test_reruns_keep_the_url_and_cannot_hide_a_wrong_commit(db, monkeypatch):
    """Best of three passes, but the first try reached another commit: still not a green gate."""
    monkeypatch.setattr(settings, "gate_scenario_span_grace_s", 0)
    gate = _drive_setup(db, scenario_ids=("sc1",))
    gate.git_ref, gate.endpoint_url = SHA, "https://pr-7.acme.dev/chat"
    endpoint = db.get(models.AgentEndpoint, "a1")
    endpoint.token_encrypted, endpoint.approved_hosts = "enc", [rule("pr-*.acme.dev")]
    db.commit()
    called: list = []

    def run(self, project_id, slug, scenario, endpoint, **kw):
        called.append((endpoint.url, endpoint.token_encrypted))
        n = len(called)
        return {"conversation_id": f"c{n}", "trace_ids": [f"t{n}"], "turns": [{}], "error": "",
                "revisions": [OTHER if n == 1 else SHA]}

    monkeypatch.setattr(settings, "gate_scenario_concurrency", 1)
    monkeypatch.setattr(SimulationService, "run_scenario", run)
    svc = _svc(db, _GateReader(scores={
        "t1": [{"name": "q", "verdict": "FAIL"}],
        "t2": [{"name": "q", "verdict": "PASS"}], "t3": [{"name": "q", "verdict": "PASS"}],
    }))
    svc.run_gate(PROJECT, "a1", with_scenarios=True, gate_run_id="g1", finalize=False)
    assert svc.grade_scenarios("g1", project_id=PROJECT).finished_at is None
    svc.rerun_failed("g1", project_id=PROJECT)
    gate = svc.grade_scenarios("g1", project_id=PROJECT)
    assert called == [("https://pr-7.acme.dev/chat", "")] * 3
    assert gate.passed == 1
    assert (gate.status, gate.revision_check) == ("INCONCLUSIVE", "MISMATCH")


# ── the routes ───────────────────────────────────────────────────────────────


@pytest.fixture
def api(client, sync_db, monkeypatch):  # noqa: F811
    import tracely.api.routers.gate as gate_router

    with sync_db() as s:
        Base.metadata.create_all(s.get_bind(), tables=[models.GateRun.__table__])
    queued: list = []
    monkeypatch.setattr(gate_router, "SyncSessionLocal", sync_db)
    monkeypatch.setattr(gate_router.run_scenario_gate_task, "delay", lambda *a, **k: queued.append(a))
    return client, sync_db, queued


async def test_ci_can_target_an_approved_preview_only(api, monkeypatch):
    client, maker, queued = api
    tok, pid = await _owner(client)
    auth = {"Authorization": f"Bearer {tok}"}
    with maker() as s:
        s.add(models.Agent(id="a1", project_id=pid, slug="bot"))
        s.commit()

    async def simulate(url):
        return await client.post(
            "/api/gate/simulate", headers=auth, json={"agent": "bot", "endpoint_url": url}
        )

    assert (await simulate("https://pr-7.acme.dev/chat")).status_code == 400  # no endpoint yet

    async def save(hosts):
        return await client.put(
            "/api/agents/bot/endpoint", headers=auth, json={"url": SAVED, "approved_hosts": hosts}
        )

    assert (await save([{"host": "*.vercel.app"}])).status_code == 400
    assert (await save("x")).status_code == 400
    assert (await save([{"host": "PR-*.acme.dev"}])).status_code == 200
    got = (await client.get("/api/agents/bot/endpoint", headers=auth)).json()
    assert got["approved_hosts"] == [{"host": "pr-*.acme.dev", "credentials": False}]
    # A save that does not mention the hosts keeps them.
    await client.put("/api/agents/bot/endpoint", headers=auth, json={"url": SAVED})

    for bad in ("https://evil.test/", 7, ["https://pr-7.acme.dev/"]):
        assert (await simulate(bad)).status_code == 400
    assert not queued

    r = await simulate("https://pr-7.acme.dev/chat?bypass=s3cret")
    assert r.status_code == 200, r.text
    assert r.json()["endpoint_url"] == "https://pr-7.acme.dev/chat"
    assert len(queued) == 1
    with maker() as s:
        assert s.scalars(select(models.GateRun)).one().endpoint_url.endswith("?bypass=s3cret")
        assert s.get(models.AgentEndpoint, "a1").url == SAVED

    import tracely.api.routers.gate as gate_router

    def private(url):
        raise UnsafeURL("resolves to a non-public address")

    monkeypatch.setattr(gate_router, "assert_public_url", private)
    assert (await simulate("https://pr-7.acme.dev/chat")).status_code == 400
    assert len(queued) == 1
