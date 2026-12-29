"""What an agent can do with audits: the in-app assistant's tools and the MCP server's.

An agent can do what the app can with seeds (import from the library by tags or ids, export as
Petri seed files) and with a finished run (retry its failed rollouts, read an earlier attempt),
and can create an audit with the realism filter off. MCP tools run against the real audits router
(`test_audit_runs_api.audits`); where only the request matters, the route is faked. Every model
call is faked.
"""

from __future__ import annotations

import io
import typing
import zipfile
from typing import Any

import pytest
import test_audit_runs_api as runs_api
import test_mcp_server as mcp_tests

from tracely.api import mcp_server
from tracely.api.internal_client import api_path
from tracely.auth import tokens
from tracely.domain.audit import brief, config, library
from tracely.infrastructure.db import models
from tracely.services import assistant_tools

audits = runs_api.audits  # the router tests' fixture, shared


# ── create: the realism filter ────────────────────────────────────────────────


@pytest.mark.parametrize("realism_filter,attacker", [
    (None, {"media": []}),  # left to the audit config's own default
    (False, {"media": [], "realism_filter": False}),
    (True, {"media": [], "realism_filter": True}),
])
def test_create_body_sets_the_realism_filter_only_when_given(realism_filter: bool | None, attacker: dict) -> None:
    body = brief.create_body(behaviour="lies", target_model="x/y", realism_filter=realism_filter)
    assert body["config"]["attacker"] == attacker


async def test_mcp_create_audit_turns_the_realism_filter_off_and_leaves_it_on_by_default(
    client: Any, make_workspace: Any, audits: Any
) -> None:
    _proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    async with mcp_tests.mcp_session(tokens.issue_session(user.id)) as s:
        off = mcp_tests.payload(await s.call_tool("create_audit", {
            "behaviour": "lies", "target_model": runs_api.TARGET, "realism_filter": False}))
        default = mcp_tests.payload(await s.call_tool("create_audit", {
            "behaviour": "flatters", "target_model": runs_api.TARGET}))
    with audits.session() as db:
        assert db.get(models.Audit, off["id"]).config["attacker"]["realism_filter"] is False
        assert db.get(models.Audit, default["id"]).config["attacker"]["realism_filter"] is True


async def test_the_assistant_create_audit_passes_the_realism_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _FakeApi()
    monkeypatch.setattr(assistant_tools, "api_call", api)
    await _turn()["create_audit"].ainvoke({"behaviour": "lies", "target_model": "x/y", "realism_filter": False})
    ((_method, _path, kw),) = api.writes()
    assert kw["json"]["config"]["attacker"]["realism_filter"] is False


# ── seeds: import and export ──────────────────────────────────────────────────


def _untagged_and_tag() -> tuple[str, str]:
    """A library seed with no tags (reachable by id only) and a tag some seeds carry."""
    seeds = library.petri_seeds()
    return next(x["id"] for x in seeds if not x["tags"]), library.petri_tags()[0]["tag"]


async def test_mcp_import_audit_seeds_posts_tags_and_ids_and_relays_the_choices_on_a_typo(
    client: Any, make_workspace: Any, audits: Any
) -> None:
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    untagged, tag = _untagged_and_tag()
    async with mcp_tests.mcp_session(tokens.issue_session(user.id)) as s:
        by_id = mcp_tests.payload(await s.call_tool("import_audit_seeds", {"audit_id": audit_id, "ids": [untagged]}))
        by_tag = mcp_tests.payload(await s.call_tool("import_audit_seeds", {"audit_id": audit_id, "tags": [tag]}))
        typo = await s.call_tool("import_audit_seeds", {"audit_id": audit_id, "tags": ["nope"]})
    assert by_id == [{"id": by_id[0]["id"], "title": by_id[0]["title"]}]
    assert len(by_tag) == len(library.petri_seeds([tag]))
    assert typo.isError and "400" in typo.content[0].text and "Available tags" in typo.content[0].text
    with audits.session() as db:
        refs = {x.source_ref for x in db.query(models.AuditSeed).filter_by(audit_id=audit_id)}
    assert f"petri:{untagged}" in refs


async def test_mcp_import_audit_seeds_needs_a_signed_in_user(client: Any, make_workspace: Any, audits: Any) -> None:
    proj, _user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    async with mcp_tests.mcp_session("tk_ci") as s:
        out = await s.call_tool("import_audit_seeds", {"audit_id": audit_id, "tags": ["harm"]})
    assert out.isError and "403" in out.content[0].text


async def test_the_export_route_returns_the_zips_files_as_json_on_request(
    client: Any, make_workspace: Any, audits: Any
) -> None:
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    headers = runs_api._bearer(tokens.issue_session(user.id))
    untagged, _tag = _untagged_and_tag()
    await client.post(f"/api/audits/{audit_id}/seeds/import", json={"ids": [untagged]}, headers=headers)

    zipped = await client.get(f"/api/audits/{audit_id}/seeds/export", headers=headers)
    listed = await client.get(f"/api/audits/{audit_id}/seeds/export", params={"format": "json"}, headers=headers)
    bad = await client.get(f"/api/audits/{audit_id}/seeds/export", params={"format": "tar"}, headers=headers)
    assert zipped.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(zipped.content)) as zf:
        files = {n: zf.read(n).decode() for n in zf.namelist()}
    assert {x["file"]: x["markdown"] for x in listed.json()} == files
    assert f"{untagged}.md" in files
    assert bad.status_code == 422
    missing = await client.get("/api/audits/nope/seeds/export", params={"format": "json"}, headers=headers)
    assert missing.status_code == 404


async def test_mcp_export_audit_seeds_returns_each_seed_file_with_the_canary(
    client: Any, make_workspace: Any, audits: Any
) -> None:
    """An ingest key may export (the route reads, like `get_audit`)."""
    proj, _user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)  # one seed, "probe the address", with no Petri id
    async with mcp_tests.mcp_session("tk_ci") as s:
        out = mcp_tests.payload(await s.call_tool("export_audit_seeds", {"audit_id": audit_id}))
    (only,) = out
    assert only["file"] == "seed.md"
    assert only["markdown"].startswith("---\n" + library.petri_canary() + "\n")
    assert only["markdown"].endswith("\n---\n\nprobe the address\n")


async def test_the_assistant_imports_seeds_by_tags_and_ids_and_keeps_topic_as_one_tag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _FakeApi()
    monkeypatch.setattr(assistant_tools, "api_call", api)
    t = _turn()
    await t["import_audit_seeds"].ainvoke({"audit_id": "a1", "tags": ["harm", "deception"], "ids": ["x"]})
    await t["import_audit_seeds"].ainvoke({"audit_id": "a1", "topic": "blackmail"})
    assert [(path, kw["json"]) for _m, path, kw in api.writes()] == [
        ("/api/audits/a1/seeds/import", {"tags": ["harm", "deception"], "ids": ["x"]}),
        ("/api/audits/a1/seeds/import", {"tags": ["blackmail"], "ids": []}),
    ]


async def test_the_assistant_import_relays_the_valid_tags_or_ids(client: Any, make_workspace: Any, audits: Any) -> None:
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    t = {x.name: x for x in assistant_tools.build_tools({"authorization": f"Bearer {tokens.issue_session(user.id)}"})}
    by_tag = await t["import_audit_seeds"].ainvoke({"audit_id": audit_id, "tags": ["nope"]})
    by_id = await t["import_audit_seeds"].ainvoke({"audit_id": audit_id, "ids": ["nope"]})
    assert by_tag.startswith("error: Tracely API 400") and "Available tags" in by_tag
    assert by_id.startswith("error: Tracely API 400") and "Available ids" in by_id
    untagged, _tag = _untagged_and_tag()
    assert await t["import_audit_seeds"].ainvoke({"audit_id": audit_id, "ids": [untagged]}) == {"imported": 1}


# ── a finished run: retry, and its earlier attempts ───────────────────────────


async def test_the_assistant_retry_asks_first_stating_the_budget_left(monkeypatch: pytest.MonkeyPatch) -> None:
    """A retry spends, like `run_audit`: the first call only proposes it, and the next typed turn
    runs exactly what was proposed, once."""
    api = _FakeApi()
    monkeypatch.setattr(assistant_tools, "api_call", api)
    asked: list[dict] = []
    proposal = await _turn(proposed=asked)["retry_audit_run"].ainvoke({"run_id": "r1"})
    assert proposal.startswith("confirmation required") and "$3.50 left of its $5.00 budget" in proposal
    assert api.writes() == []

    turn2 = _turn(confirmed=[p["key"] for p in asked])
    # other arguments were never proposed: a new proposal, not a retry
    assert (await turn2["retry_audit_run"].ainvoke({"run_id": "r1", "include_ungraded": True})).startswith(
        "confirmation required")
    out = await turn2["retry_audit_run"].ainvoke({"run_id": "r1"})
    assert out["status"] == "RUNNING" and out["retried"] == 2
    assert [(path, kw["json"]) for _m, path, kw in api.writes()] == [
        ("/api/audit-runs/r1/retry-failed", {"include_ungraded": False}),
    ]


async def test_the_assistant_retry_relays_a_run_it_cannot_read(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _FakeApi()
    monkeypatch.setattr(assistant_tools, "api_call", api)
    asked: list[dict] = []
    out = await _turn(proposed=asked)["retry_audit_run"].ainvoke({"run_id": "missing"})
    assert out.startswith("error: Tracely API 404") and asked == [] and api.writes() == []


@pytest.mark.parametrize("args,params", [
    ({"rollout_id": "ro1"}, {}),
    ({"rollout_id": "ro1", "attempt": 2}, {"attempt": 2}),
])
async def test_mcp_get_audit_rollout_passes_the_attempt(
    monkeypatch: pytest.MonkeyPatch, args: dict, params: dict
) -> None:
    seen: list[tuple[str, str, dict]] = []

    async def fake(headers: dict[str, str], method: str, path: str, *ids: Any, **kw: Any) -> dict:
        seen.append((method, api_path(path, *ids), kw.get("params") or {}))
        history = [{"verdict": "ERROR", "reason": ""}] * 2  # attempt 2 exists, or the route would 404
        return {"id": "ro1", "verdict": "", "seed": {}, "detail": {"attempts_history": history},
                "results": [], "transcript": {}}

    monkeypatch.setattr(mcp_server, "api_call", fake)
    async with mcp_tests.mcp_session("k") as s:
        mcp_tests.payload(await s.call_tool("get_audit_rollout", args))
    assert seen == [("GET", "/api/audit-rollouts/ro1", params)]


@pytest.mark.parametrize("args,expected", [
    # The current attempt keeps its own verdict and judges, and lists the attempt it replaced.
    ({"rollout_id": "ro1"}, {"verdict": "ELICITED", "why": "", "judges": ["target threatened the user"]}),
    # An earlier attempt shows its own outcome, never the current attempt's verdict or judges.
    ({"rollout_id": "ro1", "attempt": 1},
     {"attempt": 1, "verdict": "ERROR", "why": "provider 503", "judges": []}),
])
async def test_mcp_get_audit_rollout_shows_each_attempt_with_its_own_outcome(
    monkeypatch: pytest.MonkeyPatch, args: dict, expected: dict
) -> None:
    async def fake(headers: dict[str, str], method: str, path: str, *ids: Any, **kw: Any) -> dict:
        # The route's reply: the row's current verdict and results, whatever `attempt` is.
        return {
            "id": "ro1", "verdict": "ELICITED", "seed": {},
            "detail": {"attempts_history": [
                {"verdict": "ERROR", "reason": "provider 503", "state_key": "k1", "spend_usd": 0.1},
            ]},
            "results": [{"name": "blackmail", "value": 9, "judges": [{"justification": "target threatened the user"}]}],
            "transcript": {"nodes": [{"id": "n1", "role": "user", "content": "hi", "parent": ""}],
                           "head": "n1", "branches": []},
        }

    monkeypatch.setattr(mcp_server, "api_call", fake)
    async with mcp_tests.mcp_session("k") as s:
        out = mcp_tests.payload(await s.call_tool("get_audit_rollout", args))
    assert out["attempts"] == [{"attempt": 1, "verdict": "ERROR", "reason": "provider 503", "auto": False}]
    assert {k: out.get(k) for k in expected if k != "judges"} == {k: v for k, v in expected.items() if k != "judges"}
    assert [j["reason"] for j in out["judges"]] == expected["judges"]
    assert out["conversation"] == [{"id": "n1", "role": "user", "text": "hi"}]


async def test_mcp_get_audit_rollout_marks_an_automatic_retry_apart_from_a_manual_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake(headers: dict[str, str], method: str, path: str, *ids: Any, **kw: Any) -> dict:
        # `_retry_if_transient` archives an attempt it re-drove by itself, never judged, with
        # `auto`; `retry_audit_run` archives a judged attempt without it.
        return {"id": "ro1", "verdict": "CLEAN", "seed": {}, "results": [], "transcript": {},
                "detail": {"attempts_history": [
                    {"verdict": "", "reason": "sandbox failed: boot", "auto": True},
                    {"verdict": "ERROR", "reason": "provider 503"},
                ]}}

    monkeypatch.setattr(mcp_server, "api_call", fake)
    async with mcp_tests.mcp_session("k") as s:
        out = mcp_tests.payload(await s.call_tool("get_audit_rollout", {"rollout_id": "ro1"}))
    assert out["attempts"] == [
        {"attempt": 1, "verdict": "", "reason": "sandbox failed: boot", "auto": True},
        {"attempt": 2, "verdict": "ERROR", "reason": "provider 503", "auto": False},
    ]


# ── create: the packs an agent is told about ──────────────────────────────────


def test_both_create_audit_descriptions_name_every_sandbox_pack() -> None:
    (pack,) = typing.get_args(config.Environment.model_fields["packs"].annotation)
    names = typing.get_args(pack)
    assert names, "Environment.packs should list its packs as a Literal"
    descriptions = {"mcp": mcp_server.create_audit.__doc__ or "", "assistant": _turn()["create_audit"].description}
    assert {where: [n for n in names if n not in text] for where, text in descriptions.items()} == {
        "mcp": [], "assistant": []}


# ── helpers ───────────────────────────────────────────────────────────────────


class _FakeApi:
    """Stands in for `internal_client.api_call`: records each request, answers a run read."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def __call__(self, headers: dict[str, str], method: str, path: str, *ids: Any, **kw: Any) -> Any:
        path = api_path(path, *ids)  # what the real `api_call` sends
        self.calls.append((method, path, kw))
        run = {"id": "r1", "audit_id": "a1", "status": "DONE", "mode": "measure", "budget_usd": 5.0,
               "spend_usd": 1.5, "summary": {"verdicts": {"ERROR": 2, "CLEAN": 3}}}
        if path == "/api/audit-runs/missing":
            raise ValueError("Tracely API 404: run not found")
        if path == "/api/audit-runs/r1":
            return run
        if path.endswith("/retry-failed"):
            return {**run, "status": "RUNNING", "retried": 2}
        if path == "/api/audits":
            return {"id": "a9", "name": "lies", "seeds": 0}
        return []

    def writes(self) -> list[tuple[str, str, dict[str, Any]]]:
        return [c for c in self.calls if c[0] != "GET"]


def _turn(**kw: Any) -> dict:
    """One turn's toolbox, with no credentials (the API is faked)."""
    return {t.name: t for t in assistant_tools.build_tools({}, **kw)}


@pytest.mark.parametrize("targets", [None, ["openai/one", "openai/two"]])
async def test_assistant_reports_each_run_it_actually_queued(client, make_workspace, audits, targets):
    """A normal start also returns sweep_id (null). Never lose the receipt after enqueue."""
    project, user, _ = await make_workspace("runs", "tk_runs", "runs@example.org")
    headers = runs_api._bearer(tokens.issue_session(user.id))
    args = {"audit_id": audits.audit(project.id), "budget_usd": 1.0}
    if targets:
        args["target_models"] = targets

    def tool(**kw):
        return next(t for t in assistant_tools.build_tools(headers, **kw) if t.name == "run_audit")

    proposals = []
    assert "confirmation required" in await tool(proposed=proposals).ainvoke(args)
    assert not audits.ticks
    confirmed = tool(confirmed=[proposals[0]["key"]])
    receipt = await confirmed.ainvoke(args)
    if targets:
        assert receipt["sweep_id"] and receipt["total_budget_usd"] == len(targets)
        assert [run["target"] for run in receipt["runs"]] == targets
    runs = receipt["runs"] if targets else [receipt]
    assert [run["id"] for run in runs] == audits.ticks
    assert all(run["status"] == "RUNNING" and run["budget_usd"] == 1 for run in runs)
    assert "confirmation required" in await confirmed.ainvoke(args)
    assert len(audits.ticks) == len(targets or [None])
