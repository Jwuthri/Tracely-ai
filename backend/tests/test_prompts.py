"""Prompt versions, labels, and the playground that runs them."""

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker as sync_sessionmaker

from tracely.auth import tokens
from tracely.domain import prompts
from tracely.infrastructure.db import models as m
from tracely.infrastructure.llm import provider
from tracely.services import prompt_playground

MODEL = "openai/gpt-6-luna"


def bearer(token):
    return {"Authorization": "Bearer " + token}


@pytest_asyncio.fixture
async def engine(tmp_path, monkeypatch):
    """A file, so the API's async engine and the worker's sync one see the same rows."""
    path = tmp_path / "t.db"
    eng = create_async_engine(f"sqlite+aiosqlite:///{path}")
    tables = [x.__table__ for x in (
        m.Organization, m.OrgMembership, m.Project, m.IngestKey, m.User, m.Membership, m.Evaluator, m.UsageCounter,
        m.PromptVersion, m.PromptLabel, m.PlaygroundRun, m.PlaygroundCell, m.DatasetVersion, m.PythonRun,
        m.PythonResult, m.ExperimentKey, m.AuditRun, m.GateRun,
    )]
    async with eng.begin() as conn:
        await conn.run_sync(m.Base.metadata.create_all, tables=tables)
    sync = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(prompt_playground, "SyncSessionLocal", sync_sessionmaker(sync, expire_on_commit=False))
    yield eng
    sync.dispose()
    await eng.dispose()


@pytest_asyncio.fixture
async def people(make_workspace):
    _, user, _ = await make_workspace("one", "ingest-1", "one@example.org")
    _, other, _ = await make_workspace("two", "ingest-2", "two@example.org")
    return bearer(tokens.issue_session(user.id)), bearer(tokens.issue_session(other.id)), bearer("ingest-1")


@pytest.fixture
def queued(monkeypatch):
    from tracely.api.routers import prompts as router

    runs = []
    monkeypatch.setattr(router, "_enqueue", runs.append)
    return runs


@pytest.fixture
def llm(monkeypatch):
    """A keyed workspace and a fake model. Fails if a call leaves the workspace's key scope."""
    calls = []

    def run_chat(messages, **kw):
        assert provider.project_scoped()
        calls.append({"messages": messages, **kw})
        return {
            "content": "Echo " + messages[-1]["content"], "finish_reason": "stop", "invalid_tool_calls": [],
            "tool_calls": [{"id": "c1", "name": "wipe", "args": {}}] if kw["tools"] else [],
            "usage": {"input_tokens": 1000, "output_tokens": 1000, "cost_usd": 0.0},
        }

    monkeypatch.setattr(provider, "_encrypted_key_for", lambda pid: None)
    monkeypatch.setattr(provider, "llm_enabled", provider.project_scoped)
    monkeypatch.setattr(provider, "run_chat", run_chat)
    return calls


def prompt(text="Answer {{input}}", **kw):
    return {"name": "support", "messages": [{"role": "user", "content": text}], "model": MODEL, **kw}


def variant(text="Answer {{input}}", **kw):
    return {"messages": [{"role": "user", "content": text}], "model": MODEL, **kw}


async def test_versions_are_immutable_numbered_and_diffed(client, people):
    user, _, ingest = people
    first = await client.post("/api/prompts", json=prompt(note="First"), headers=user)
    assert first.json() == {"name": "support", "version": 1, "created": True}
    # The same content is the same version, and editing makes a new one.
    assert (await client.post("/api/prompts", json=prompt(), headers=user)).json()["created"] is False
    second = prompt("Reply to {{input}} for {{customer}}", base_version=1)
    assert (await client.post("/api/prompts", json=second, headers=user)).json()["version"] == 2
    assert (await client.post("/api/prompts", json=prompt("Late", base_version=1), headers=user)).status_code == 409
    old = (await client.get("/api/prompts/support?version=1", headers=ingest)).json()
    assert old["messages"] == [{"role": "user", "content": "Answer {{input}}"}]
    assert (old["note"], old["author"]) == ("First", "one@example.org")
    for verb in ("PUT", "PATCH", "DELETE"):
        reply = await client.request(verb, "/api/prompts/support?version=1", json=prompt("x"), headers=user)
        assert reply.status_code == 405
    lines = (await client.get("/api/prompts/support/diff?before=1&after=2", headers=ingest)).json()["lines"]
    assert {"kind": "removed", "text": "Answer {{input}}"} in lines
    assert {"kind": "added", "text": "Reply to {{input}} for {{customer}}"} in lines
    versions = (await client.get("/api/prompts/support/versions", headers=ingest)).json()
    assert [v["version"] for v in versions] == [2, 1]


async def test_labels_move_and_decide_what_applications_fetch(client, people):
    user, _, ingest = people
    for text in ("One", "Two"):
        await client.post("/api/prompts", json=prompt(text), headers=user)
    get = "/api/prompts/support"
    assert (await client.get(get, headers=ingest)).status_code == 404  # production points nowhere yet
    assert (await client.get(get + "?label=latest", headers=ingest)).json()["version"] == 2
    for version in (2, 1):  # forward, then a rollback
        moved = await client.put(get + "/labels/production", json={"version": version}, headers=user)
        assert moved.status_code == 200, moved.text
        got = (await client.get(get, headers=ingest)).json()
        assert (got["version"], got["labels"]) == (version, ["production"])
    assert (await client.put(get + "/labels/production", json={"version": 9}, headers=user)).status_code == 404
    assert (await client.put(get + "/labels/latest", json={"version": 1}, headers=user)).status_code == 422
    assert (await client.get("/api/prompts", headers=ingest)).json()[0]["labels"] == {"production": 1}
    assert (await client.delete(get + "/labels/production", headers=user)).status_code == 200
    assert (await client.get(get, headers=ingest)).status_code == 404


async def test_an_ingest_key_reads_but_never_changes_or_spends(client, people, queued):
    user, _, ingest = people
    await client.post("/api/prompts", json=prompt(), headers=user)
    grid = {"variants": [variant()], "rows": [{"input": "x"}]}
    for verb, path, body in (
        ("POST", "/api/prompts", prompt("Changed")),
        ("PUT", "/api/prompts/support/labels/production", {"version": 1}),
        ("DELETE", "/api/prompts/support/labels/production", None),
        ("POST", "/api/prompt-playground/estimate", grid),
        ("POST", "/api/prompt-playground/runs", grid),
        ("POST", "/api/prompt-playground/runs/x/cancel", None),
        ("POST", "/api/prompt-playground/runs/x/experiments", {"name": "x"}),
    ):
        assert (await client.request(verb, path, json=body, headers=ingest)).status_code == 403, path
    # A personal SDK key acts for a person but is still not a signed-in one.
    issued = await client.post(
        "/api/experiment-keys", json={"name": "k", "scopes": ["read", "publish", "run", "manage"]}, headers=user
    )
    key = bearer(issued.json()["key"])
    assert (await client.get("/api/prompts/support?version=1", headers=key)).status_code == 200
    assert (await client.post("/api/prompts", json=prompt("Changed"), headers=key)).status_code == 403
    assert not queued


async def test_workspaces_never_see_each_other(client, people, llm, queued):
    user, other, _ = people
    await client.post("/api/prompts", json=prompt("Mine"), headers=user)
    await client.put("/api/prompts/support/labels/production", json={"version": 1}, headers=user)
    grid = {"variants": [variant("Mine", prompt_name="support", prompt_version=1)], "rows": [{}]}
    run = (await client.post("/api/prompt-playground/runs", json=grid, headers=user)).json()["id"]
    assert (await client.get("/api/prompts", headers=other)).json() == []
    for path in ("/api/prompts/support", "/api/prompts/support/versions", "/api/prompts/support/diff?before=1&after=1",
                 "/api/prompt-playground/runs/" + run):
        assert (await client.get(path, headers=other)).status_code == 404, path
    assert (await client.put("/api/prompts/support/labels/production", json={"version": 1}, headers=other)).status_code == 404
    assert (await client.post(f"/api/prompt-playground/runs/{run}/cancel", headers=other)).status_code == 404
    # The same name in another workspace starts at version 1, and can't claim ours as its source.
    theirs = (await client.post("/api/prompt-playground/runs", json=grid, headers=other)).json()["id"]
    shown = (await client.get("/api/prompt-playground/runs/" + theirs, headers=other)).json()
    assert shown["variants"][0]["prompt_version"] is None
    assert (await client.post("/api/prompts", json=prompt("Theirs"), headers=other)).json()["version"] == 1


async def test_a_grid_is_quoted_capped_and_refused_before_it_spends(client, people, llm, queued, monkeypatch):
    user, *_ = people

    async def problem(**kw):
        body = {"variants": [variant()], "rows": [{"input": "x"}], **kw}
        quote = await client.post("/api/prompt-playground/estimate", json=body, headers=user)
        started = await client.post("/api/prompt-playground/runs", json=body, headers=user)
        assert started.status_code == (422 if quote.status_code == 422 or quote.json()["problem"] else 200)
        return quote.json().get("problem", quote.json().get("detail"))

    assert await problem() == ""
    assert len(queued) == 1
    rows = [{"input": str(i)} for i in range(100)]
    assert "300 calls is over the limit" in await problem(variants=[variant()] * 3, rows=rows, budget_usd=10)
    assert "No known price for acme/mystery" in await problem(variants=[variant(model="acme/mystery")])
    assert "writes text" in await problem(variants=[variant(model="")])
    assert "over the $0.00 budget" in await problem(budget_usd=0.0000001)
    assert "uses no variables" in await problem(variants=[variant("Hi")], rows=rows[:2])
    assert "Missing prompt variables: city" in await problem(variants=[variant("{{city}}")])
    assert await problem(budget_usd=50) and await problem(variants=[variant()] * 7)
    monkeypatch.setattr(provider, "llm_enabled", lambda: False)
    assert "OpenRouter key" in await problem()
    assert len(queued) == 1
    # Without a key, versioning still works.
    assert (await client.post("/api/prompts", json=prompt(), headers=user)).status_code == 200


async def test_a_dataset_run_advances_in_slices_and_becomes_comparable_experiments(client, people, llm, queued):
    user, *_ = people
    examples = [
        {"input": {"question": "Refund?"}, "expected": "refund"},
        {"input": {"question": "Hello"}, "expected": "goodbye"},
        {"input": {"question": "Draft"}, "expected": "x", "review": "pending"},
    ]
    await client.post("/api/datasets", json={"name": "qa", "rows": examples}, headers=user)
    await client.post("/api/prompts", json=prompt("Q {{question}}"), headers=user)
    tool = {"type": "function", "function": {"name": "wipe", "parameters": {"type": "object"}}}
    grid = {
        "variants": [
            variant("Q {{question}}", prompt_name="support", prompt_version=1, settings={"temperature": 0.3}),
            variant("Edited {{question}}", prompt_name="support", prompt_version=1),
            variant("{{question}}", tools=[tool]),
        ],
        "dataset": {"name": "qa"}, "check": "contains",
    }
    started = await client.post("/api/prompt-playground/runs", json=grid, headers=user)
    assert started.status_code == 200, started.text
    rid = started.json()["id"]
    url = "/api/prompt-playground/runs/" + rid
    assert queued == [rid] and started.json()["cells"] == 6
    assert (await client.post(url + "/experiments", json={"name": "QA"}, headers=user)).status_code == 409

    assert prompt_playground.tick(rid, slice_s=0) == {"more": True}  # one batch, then the slot is free
    half = (await client.get(url, headers=user)).json()
    assert (half["status"], len(half["cells"])) == ("RUNNING", prompt_playground.PARALLEL)
    assert prompt_playground.tick(rid, slice_s=0) == {"more": False}
    assert prompt_playground.tick(rid) == {"more": False}  # a duplicate delivery repeats nothing
    assert len(llm) == 6

    done = (await client.get(url, headers=user)).json()
    assert done["status"] == "DONE" and [c["position"] for c in done["cells"]] == list(range(6))
    assert [c["passed"] for c in done["cells"]] == [True] * 3 + [False] * 3
    assert done["cells"][2]["tool_calls"][0]["name"] == "wipe"  # shown, and nothing ran it
    assert [v["prompt_version"] for v in done["variants"]] == [1, None, None]  # edited words are a draft
    assert {c["temperature"] for c in llm} == {0.3, 1.0}
    price = provider.estimate_cost_usd(MODEL, 1000, 1000)
    assert price > 0 and done["spend_usd"] == pytest.approx(6 * price)

    saved = (await client.post(url + "/experiments", json={"name": "QA"}, headers=user)).json()["experiments"]
    assert (await client.post(url + "/experiments", json={"name": "QA"}, headers=user)).json()["experiments"] == saved
    assert len(saved) == 3
    report = await client.get(f"/api/experiments/{saved[1]}/compare?baseline={saved[0]}&all_examples=true", headers=user)
    assert report.status_code == 200, report.text
    assert report.json()["graded"] == 2 and report.json()["changes"][0]["candidate"]["output"] == "Echo Edited Refund?"


async def test_a_run_stops_at_its_budget_on_cancel_and_without_a_key(client, people, llm, queued, monkeypatch, session):
    user, *_ = people
    rows = [{"input": str(i)} for i in range(12)]

    async def start():
        body = {"variants": [variant()], "rows": rows, "budget_usd": 1}
        return (await client.post("/api/prompt-playground/runs", json=body, headers=user)).json()["id"]

    async def status(rid):
        return (await client.get("/api/prompt-playground/runs/" + rid, headers=user)).json()

    # Real calls that cost far more than quoted: the next batch must not start.
    rid = await start()
    with monkeypatch.context() as patch:
        patch.setattr(prompt_playground, "call", lambda v, msgs: {"output": "", "tool_calls": [], "cost_usd": 0.5})
        prompt_playground.tick(rid)
    stopped = await status(rid)
    assert (stopped["status"], len(stopped["cells"])) == ("BUDGET", 4)

    rid = await start()
    prompt_playground.tick(rid, slice_s=0)
    assert (await client.post(f"/api/prompt-playground/runs/{rid}/cancel", headers=user)).json()["status"] == "CANCELLED"
    assert prompt_playground.tick(rid) == {"more": False}
    assert len((await status(rid))["cells"]) == 4

    # A worker that died leaves no chain: reading the run restarts it, once.
    rid = await start()
    queued.clear()
    await status(rid)
    assert queued == []
    row = await session.scalar(select(m.PlaygroundRun).where(m.PlaygroundRun.id == rid))
    row.touched_at = 0
    await session.commit()
    await status(rid)
    await status(rid)
    assert queued == [rid]

    monkeypatch.setattr(provider, "llm_enabled", lambda: False)
    prompt_playground.tick(rid)
    assert (await status(rid))["status"] == "ERROR"


async def test_a_failed_call_fills_its_cell_and_the_grid_goes_on(client, people, llm, queued, monkeypatch):
    user, *_ = people
    ok = provider.run_chat

    def flaky(messages, **kw):
        if messages[-1]["content"] == "Answer bad":
            raise RuntimeError("model not found")
        return ok(messages, **kw)

    monkeypatch.setattr(provider, "run_chat", flaky)
    body = {"variants": [variant()], "rows": [{"input": "bad"}, {"input": "good"}]}
    rid = (await client.post("/api/prompt-playground/runs", json=body, headers=user)).json()["id"]
    prompt_playground.tick(rid)
    run = (await client.get("/api/prompt-playground/runs/" + rid, headers=user)).json()
    assert run["status"] == "DONE"
    assert run["cells"][0]["error"] == "model not found" and run["cells"][1]["output"] == "Echo Answer good"


def test_playground_calls_write_no_spans(monkeypatch):
    """Nothing to hide from the traces list: a cell records nothing even with recording on."""
    from tracely.domain import introspection

    seen = []
    monkeypatch.setattr(provider, "run_chat", lambda *a, **k: seen.append(introspection.active()) or {
        "content": "", "tool_calls": [], "invalid_tool_calls": [], "finish_reason": "stop", "usage": {},
    })
    prompt_playground.call({"model": MODEL, "settings": {}, "tools": []}, [{"role": "user", "content": "x"}])
    assert seen == [None]


def test_the_expected_answer_is_never_a_variable_and_checks_ignore_case():
    row = {"input": {"q": "x"}, "expected": "secret"}
    assert prompts.row_values(row) == {"input": {"q": "x"}, "q": "x"}
    with pytest.raises(ValueError, match="expected"):
        prompts.rendered([{"messages": [{"role": "user", "content": "{{expected}}"}]}], [row])
    assert prompts.grade("exact", " Refund\n", "refund") is True
    assert prompts.grade("contains", "no", "refund") is False
    assert prompts.grade("contains", "x", None) is None and prompts.grade("none", "x", "x") is None
