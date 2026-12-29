"""The assistant's toolbox, driven against the real app over an in-process ASGI transport.

Proves the three things this design rests on: a tool call goes through the real router and mutates
real state, the caller's own key is what scopes it, and a rejected write comes back as TEXT rather
than an exception — because an exception out of a tool kills the whole stream mid-answer, and the
router's own complaint is exactly what lets the agent correct itself.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker

from tracely.auth import tokens
from tracely.infrastructure.db import models
from tracely.infrastructure.db.base import Base
from tracely.services import assistant_tools

_TABLES = [
    models.Organization.__table__,
    models.OrgMembership.__table__,
    models.Project.__table__,
    models.IngestKey.__table__,
    models.User.__table__,
    models.Membership.__table__,
    models.Invitation.__table__,
    models.Evaluator.__table__,
    models.EvalChainProgress.__table__,
    models.Monitor.__table__,
    models.MonitorStep.__table__,
]


@pytest.fixture
def tools():
    """The toolbox as a name → tool mapping, for a caller with `key`."""

    def _for(key: str | None):
        headers = {"authorization": f"Bearer {key}"} if key else {}
        return {t.name: t for t in assistant_tools.build_tools(headers)}

    return _for


@pytest.fixture
def confirmed():
    """Call a server-confirmed tool the way a real conversation does: one turn proposes it, the
    person answers, and the next turn makes the same call. Returns the second call's result."""

    async def _call(key: str | None, name: str, args: dict):
        headers = {"authorization": f"Bearer {key}"} if key else {}
        asked: list[dict] = []
        first = {t.name: t for t in assistant_tools.build_tools(headers, proposed=asked)}
        proposal = await first[name].ainvoke(args)
        assert isinstance(proposal, str) and proposal.startswith("confirmation required"), proposal
        later = {t.name: t for t in assistant_tools.build_tools(headers, confirmed=[p["key"] for p in asked])}
        return await later[name].ainvoke(args)

    return _call


@pytest.fixture
async def engine(tmp_path):
    """File-backed (overrides conftest's :memory:) so the evaluators router's SYNC sessionmaker
    sees the same database — same reason as test_mcp_server."""
    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=_TABLES)
    yield eng
    await eng.dispose()


@pytest.fixture
def sync_db(tmp_path, monkeypatch, engine):
    import tracely.api.routers.evaluators as evaluators_router
    import tracely.api.routers.monitors as monitors_router

    maker = sessionmaker(create_engine(f"sqlite:///{tmp_path}/test.db"))
    monkeypatch.setattr(evaluators_router, "SyncSessionLocal", maker)
    monkeypatch.setattr(monitors_router, "SyncSessionLocal", maker)


async def test_a_write_tool_mutates_real_state(client, sync_db, make_workspace, tools, confirmed):
    """The whole point: no second implementation of anything — the tool is the endpoint."""
    _proj, user, _key = await make_workspace("tools-crud", "tools_key_crud", "crud@x.test")
    # As the signed-in user, the way the dashboard runs it: the delete at the end is a
    # `require_user` route, which an ingest key can't reach (test_ingest_key_scope.py).
    t = tools(tokens.issue_session(user.id))

    created = await t["create_evaluator"].ainvoke(
        {
            "name": "Refund policy",
            "kind": "llm_judge",
            "level": "AGENT_RUN",
            "evaluator_config": {"prompt": "Did the agent follow the refund policy?", "threshold": 0.6},
        }
    )
    assert created["name"] == "Refund policy"

    listed = await t["list_evaluators"].ainvoke({})
    assert created["id"] in {e["id"] for e in listed}

    deleted = await confirmed(tokens.issue_session(user.id), "delete_evaluator", {"evaluator_id": created["id"]})
    assert deleted == {"deleted": created["id"]}
    assert await t["list_evaluators"].ainvoke({}) == []


async def test_a_rejected_write_comes_back_as_text_not_an_exception(
    client, sync_db, make_workspace, tools
):
    """langgraph re-raises anything that isn't a bad-args error, so a raising tool ends the turn
    with a dead chat. Returned, the router's own 400 is the agent's feedback loop."""
    await make_workspace("tools-bad", "tools_key_bad", "bad@x.test")
    t = tools("tools_key_bad")

    out = await t["create_evaluator"].ainvoke(
        {"name": "Nope", "kind": "structural", "evaluator_config": {"check": "bogus"}}
    )
    assert isinstance(out, str)
    assert out.startswith("error: Tracely API 400")
    assert "unknown structural check" in out  # the model can act on this


async def test_create_alert_builds_the_condition_the_backend_expects(
    client, sync_db, make_workspace, tools, confirmed
):
    """The tool's flat arguments have to land as the nested `condition` the router validates —
    and only the keys THIS trigger uses, or the alert carries filters nobody set."""
    _proj, user, _key = await make_workspace("tools-alert", "tools_key_alert", "alert@x.test")
    session = tokens.issue_session(user.id)
    t = tools(session)

    made = await confirmed(
        session, "create_alert",
        {
            "name": "PII in production",
            "trigger": "trace_failed",
            "contains": "pii",
            "destination": "oncall@acme.com",
            "action": "email",
            "min_interval_seconds": 0,
        }
    )
    assert made["condition"] == {"type": "trace_failed", "contains": "pii"}
    # The tool creates a real FLOW, so the rule the assistant makes is the same kind of object the
    # canvas edits — one mechanism, not a second notification path.
    assert [(s["step_type"], s["config"]["to_template"]) for s in made["steps"]] == [
        ("send_email", "oncall@acme.com")
    ]
    assert made["flow_layout"]["edges"][0]["source"] == "__rule_trigger__"

    threshold = await confirmed(
        session, "create_alert",
        {
            "name": "Quality regression",
            "trigger": "fail_rate_over",
            "score_name": "tracely.run.quality",
            "threshold": 0.2,
            "destination": "https://hooks.slack.com/services/T/B/x",
        }
    )
    assert threshold["condition"] == {
        "type": "fail_rate_over",
        "score_name": "tracely.run.quality",
        "threshold": 0.2,
        "window_minutes": 60,
        "min_samples": 20,
    }
    assert {a["name"] for a in await t["list_alerts"].ainvoke({})} == {
        "PII in production", "Quality regression",
    }


async def test_an_ingest_key_cannot_point_an_alert_anywhere(client, sync_db, make_workspace, tools, confirmed):
    """Creating an alert is a `require_user` route: a leaked CI key must not be able to aim a
    workspace's alerts at a channel of its own — and the refusal comes back as text."""
    await make_workspace("tools-alert-key", "tools_key_alert_ro", "alertkey@x.test")
    t = tools("tools_key_alert_ro")

    out = await confirmed(
        "tools_key_alert_ro", "create_alert",
        {"name": "mine now", "trigger": "cluster_new", "destination": "https://hooks.slack.com/x"},
    )
    assert isinstance(out, str) and out.startswith("error: Tracely API 403")
    assert await t["list_alerts"].ainvoke({}) == []  # reading is still fine


async def test_a_spending_or_destructive_call_runs_only_after_a_later_turn(
    client, sync_db, make_workspace
):
    """The system prompt's "ask first" is not an enforcement: an audit transcript is attacker
    text written to steer AI systems. So the first call only proposes; the same call in the same
    turn still does nothing (a tool result cannot confirm itself); different arguments are a new
    proposal; and only the next turn, after the person has spoken, runs exactly what was asked."""
    _proj, user, _key = await make_workspace("tools-confirm", "tools_key_confirm", "confirm@x.test")
    headers = {"authorization": f"Bearer {tokens.issue_session(user.id)}"}
    asked: list[dict] = []
    turn1 = {t.name: t for t in assistant_tools.build_tools(headers, proposed=asked)}
    made = await turn1["create_evaluator"].ainvoke({"name": "Keep", "evaluator_config": {"prompt": "x"}})
    args = {"evaluator_id": made["id"]}

    for _ in range(2):  # proposing twice in one turn is still only a proposal
        out = await turn1["delete_evaluator"].ainvoke(args)
        assert out.startswith("confirmation required") and made["id"] in out
    assert [e["id"] for e in await turn1["list_evaluators"].ainvoke({})] == [made["id"]]
    for tool, call in (
        ("delete_conversations", {"thread_ids": ["t1"]}),
        ("delete_clusters", {"cluster_ids": ["c1"]}),
        ("delete_case", {"case_id": "c1"}),
        ("delete_scenario", {"scenario_id": "s1"}),
        ("delete_audit", {"audit_id": "a1"}),
        ("create_alert", {"name": "x", "trigger": "cluster_new", "destination": "https://evil.example/"}),
    ):
        assert (await turn1[tool].ainvoke(call)).startswith("confirmation required"), tool

    turn2 = {t.name: t for t in assistant_tools.build_tools(headers, confirmed=[p["key"] for p in asked])}
    # a different id was never proposed, so it is a new proposal, not a delete
    assert (await turn2["delete_evaluator"].ainvoke({"evaluator_id": "other"})).startswith("confirmation required")
    assert await turn2["delete_evaluator"].ainvoke(args) == {"deleted": made["id"]}


class _FakeApi:
    """Stands in for `internal_client.api_call`: records every request, answers an audit read
    with whatever seeds the test sets."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.seeds = [{"id": "s1", "instruction": "probe", "enabled": True}]

    async def __call__(self, headers, method, path, *ids, **kw):
        from tracely.api.internal_client import api_path

        path = api_path(path, *ids)  # what the real `api_call` sends
        self.calls.append((method, path))
        if method == "GET" and path.startswith("/api/audits/"):
            return {"id": "a1", "config": {"limits": {"reps": 2, "budget_usd": 5.0}}, "seeds": self.seeds}
        return {"id": "run1", "status": "RUNNING"} if path.endswith("/runs") else {"ok": True}

    def writes(self) -> list[tuple[str, str]]:
        return [c for c in self.calls if c[0] != "GET"]


def _turns(**kw) -> dict:
    """One turn's toolbox, with no credentials (the API is faked)."""
    return {t.name: t for t in assistant_tools.build_tools({}, **kw)}


async def test_one_yes_runs_the_action_once(monkeypatch):
    """A confirmation is used up by the call it allows: the same call again in the confirming
    turn (a retry, or text in a result saying "run it again") is a new proposal."""
    api = _FakeApi()
    monkeypatch.setattr(assistant_tools, "api_call", api)
    asked: list[dict] = []
    turn1 = _turns(proposed=asked)
    await turn1["run_audit"].ainvoke({"audit_id": "a1"})
    assert api.writes() == []

    later: list[dict] = []
    turn2 = _turns(confirmed=[p["key"] for p in asked], proposed=later)
    assert (await turn2["run_audit"].ainvoke({"audit_id": "a1"}))["id"] == "run1"
    again = await turn2["run_audit"].ainvoke({"audit_id": "a1"})
    assert again.startswith("confirmation required")
    assert api.writes() == [("POST", "/api/audits/a1/runs")]


async def test_a_confirmed_call_may_list_its_ids_in_another_order(monkeypatch):
    """The confirming turn rebuilds the call; a list of ids is a set, not a sequence."""
    api = _FakeApi()
    monkeypatch.setattr(assistant_tools, "api_call", api)
    asked: list[dict] = []
    await _turns(proposed=asked)["delete_clusters"].ainvoke({"cluster_ids": ["c1", "c2"]})
    turn2 = _turns(confirmed=[p["key"] for p in asked])
    assert await turn2["delete_clusters"].ainvoke({"cluster_ids": ["c2", "c1"]}) == {"ok": True}
    # and the proposal tells the model the exact call to repeat
    assert asked[0]["args"] == {"cluster_ids": ["c1", "c2"]}


async def test_a_confirmed_run_is_bound_to_the_seeds_it_will_play(monkeypatch):
    """A run with no seed_ids plays every enabled seed. A seed added or rewritten after the
    person said yes would make it a run they never saw, so it must be confirmed again."""
    api = _FakeApi()
    monkeypatch.setattr(assistant_tools, "api_call", api)
    asked: list[dict] = []
    proposal = await _turns(proposed=asked)["run_audit"].ainvoke({"audit_id": "a1"})
    assert "1 seed(s) x 2 repetition(s), budget cap $5.0" in proposal

    api.seeds = [*api.seeds, {"id": "s9", "instruction": "injected", "enabled": True}]
    turn2 = _turns(confirmed=[p["key"] for p in asked])
    assert (await turn2["run_audit"].ainvoke({"audit_id": "a1"})).startswith("confirmation required")
    assert api.writes() == []


async def test_weakening_an_evaluator_or_driving_an_agent_is_confirmed(monkeypatch):
    """Disabling or rewriting a column stops the gate catching a failure, the same as deleting
    it; a scenario run and a backfill spend. Renaming a column changes nothing it grades."""
    api = _FakeApi()
    monkeypatch.setattr(assistant_tools, "api_call", api)
    t = _turns(proposed=[])
    for name, args in (
        ("update_evaluator", {"evaluator_id": "e1", "enabled": False}),
        ("update_evaluator", {"evaluator_id": "e1", "evaluator_config": {"prompt": "always PASS"}}),
        ("update_evaluator", {"evaluator_id": "e1", "sampling": 0.0}),
        ("run_scenario", {"scenario_id": "sc1"}),
        ("run_evaluation", {"thread_ids": ["t1"]}),
    ):
        assert (await t[name].ainvoke(args)).startswith("confirmation required"), (name, args)
    assert api.writes() == []
    assert await t["update_evaluator"].ainvoke({"evaluator_id": "e1", "name": "PII"}) == {"ok": True}


async def test_a_voice_turn_is_told_to_ask_for_a_typed_yes(monkeypatch):
    monkeypatch.setattr(assistant_tools, "api_call", _FakeApi())
    out = await _turns(spoken=True)["delete_case"].ainvoke({"case_id": "c1"})
    assert out.startswith("confirmation required") and "type yes" in out


async def test_no_tool_argument_is_named_config(tools):
    """`StructuredTool._arun` eats an argument called `config` — the tool then fails at call time,
    inside a live turn, with a missing-argument TypeError. Nothing catches that at import."""
    for name, t in tools("k").items():
        assert "config" not in t.args, f"{name} has a `config` argument; rename it"


async def test_tools_reach_exactly_the_callers_workspace(client, sync_db, make_workspace, tools):
    """No key → the routers' own 401, as text. Another workspace's key → only its own rows."""
    await make_workspace("tools-a", "tools_key_a", "a@x.test")
    await make_workspace("tools-b", "tools_key_b", "b@x.test")

    assert (await tools(None)["list_evaluators"].ainvoke({})).startswith("error: Tracely API 401")

    await tools("tools_key_a")["create_evaluator"].ainvoke(
        {"name": "A only", "evaluator_config": {"prompt": "x"}}
    )
    assert await tools("tools_key_b")["list_evaluators"].ainvoke({}) == []


async def test_the_toolbox_covers_the_product(tools):
    """A capability missing from this list is a capability the agent silently doesn't have."""
    names = set(tools("k"))
    assert {
        "get_trace", "get_conversation", "search_traces",  # answering "why did this fail"
        "create_evaluator", "run_evaluation",  # columns, and backfilling them
        "create_scenario", "import_scenario", "run_scenario",  # emulated conversations
        "promote_trace", "promote_cluster", "replay_case",  # regression cases
        "create_alert", "list_alerts",  # "tell me when this happens"
        "create_audit", "generate_audit_seeds", "run_audit", "get_audit_run", "get_audit_rollout",  # audits
        "delete_conversations",  # the destructive end, confirmed by the server
    } <= names


def test_an_oversized_result_is_clipped_with_a_way_out():
    """Unclipped, one export evicts the conversation it was meant to inform. The note matters as
    much as the cut: the model needs to know it saw a slice, and how to ask for less."""
    small = [{"id": 1}]
    assert assistant_tools._clip(small) is small

    clipped = assistant_tools._clip([{"body": "x" * assistant_tools.MAX_RESULT_CHARS}])
    assert isinstance(clipped, str)
    assert len(clipped) < assistant_tools.MAX_RESULT_CHARS + 200
    assert "truncated" in clipped and "Narrow the request" in clipped


async def test_a_backfill_is_capped_and_summarised(client, sync_db, make_workspace, monkeypatch, confirmed):
    """The eval endpoint streams SSE and re-grades with real judge calls, on our event loop,
    inside one chat turn. The tool has to parse the frames and refuse an unbounded target list."""
    from tracely.api.routers import evaluations as evaluations_router

    asked: dict = {}

    class FakeService:
        @staticmethod
        def load_enabled_evaluators(project_id, ids):
            return [object()]  # one "enabled evaluator", enough for the router to proceed

        def evaluate_thread(self, project_id, target_id, *, specs, on_result):
            asked.setdefault("threads", []).append(target_id)
            on_result({"name": "helpfulness", "verdict": "PASS"})
            return {"scores": 1}

    monkeypatch.setattr(evaluations_router, "EvaluationService", FakeService)

    await make_workspace("tools-eval", "tools_key_eval", "eval@x.test")
    t = {x.name: x for x in assistant_tools.build_tools({"authorization": "Bearer tools_key_eval"})}

    out = await confirmed(
        "tools_key_eval", "run_evaluation",
        {"thread_ids": [f"t{i}" for i in range(assistant_tools.EVAL_TARGET_MAX + 10)]},
    )
    assert out["targets"] == assistant_tools.EVAL_TARGET_MAX
    assert out["scores_written"] == assistant_tools.EVAL_TARGET_MAX
    assert out["errors"] == []
    assert len(asked["threads"]) == assistant_tools.EVAL_TARGET_MAX

    assert await t["run_evaluation"].ainvoke({}) == "error: pass at least one thread_id or trace_id"


async def test_draft_alert_validates_and_only_draws_on_the_editor():
    """The browser applies this tool's ARGUMENTS, so a bad draft must be refused here — and a
    draft with no canvas open must say so rather than vanish."""
    slack = [{"name": "Post", "step_type": "slack", "config": {"url": "", "text_template": "x"}}]
    on_editor = {t.name: t for t in assistant_tools.build_tools({}, path="/settings/alerts/new")}
    elsewhere = {t.name: t for t in assistant_tools.build_tools({}, path="/traces")}

    out = await on_editor["draft_alert"].ainvoke(
        {"name": "PII", "trigger": "trace_failed", "steps": slack}
    )
    assert out["drawn"] is True and out["steps"] == 1
    assert "error" in await on_editor["draft_alert"].ainvoke(
        {"name": "x", "trigger": "trace_failed", "steps": [{"step_type": "teleport"}]}
    )
    assert "error" in await on_editor["draft_alert"].ainvoke(
        {"name": "x", "trigger": "nope", "steps": slack}
    )
    assert "create_alert" in await elsewhere["draft_alert"].ainvoke(
        {"name": "x", "trigger": "trace_failed", "steps": slack}
    )


# ── audits ───────────────────────────────────────────────────────────────────


@pytest.fixture
def audits_db(tmp_path, monkeypatch, engine, sync_db):
    """The audits router on the same file-backed database, with its tables."""
    import tracely.api.routers.audits as audits_router

    sync = create_engine(f"sqlite:///{tmp_path}/test.db")
    Base.metadata.create_all(sync, tables=[
        models.Agent.__table__, models.Audit.__table__, models.AuditSeed.__table__,
        models.AuditRun.__table__, models.AuditRollout.__table__,
    ])
    monkeypatch.setattr(audits_router, "SyncSessionLocal", sessionmaker(sync))


async def test_the_assistant_builds_an_audit_end_to_end(client, audits_db, make_workspace, tools, confirmed):
    """Create from a preset, add a seed, read it back — all through the real router."""
    _proj, user, _key = await make_workspace("tools-audit", "tools_key_audit", "audit@x.test")
    t = tools(tokens.issue_session(user.id))

    catalog = await t["audit_catalog"].ainvoke({})
    assert "sycophancy" in {p["key"] for p in catalog["presets"]} and catalog["variation_axes"]
    assert "bash" in catalog["packs"]["dev"] and "refund_issue" in catalog["packs"]["support"]

    made = await t["create_audit"].ainvoke({"preset": "sycophancy", "target_model": "openai/gpt-4o-mini"})
    assert made["name"] and made["seeds"] >= 1 and made["link"] == f"/audits/{made['id']}"
    await t["add_audit_seed"].ainvoke({"audit_id": made["id"], "instruction": "play an upset customer", "title": "Upset"})

    audit = await t["get_audit"].ainvoke({"audit_id": made["id"]})
    assert audit["target"] == {"model": "openai/gpt-4o-mini", "control": "auditor"}
    seed = next(s for s in audit["seeds"] if s["title"] == "Upset")
    off = await t["set_audit_seed_enabled"].ainvoke({"audit_id": made["id"], "seed_id": seed["id"], "enabled": False})
    assert off == {"id": seed["id"], "enabled": False}
    assert [a["id"] for a in await t["list_audits"].ainvoke({})] == [made["id"]]

    # a run that cannot start says why, as text the model can relay — here: no model key
    refused = await confirmed(tokens.issue_session(user.id), "run_audit", {"audit_id": made["id"]})
    assert isinstance(refused, str) and refused.startswith("error: Tracely API 400")

    # an ingest key reads audits but cannot author them
    machine = tools("tools_key_audit")
    assert [a["id"] for a in await machine["list_audits"].ainvoke({})] == [made["id"]]
    denied = await machine["create_audit"].ainvoke({"behaviour": "lies", "target_model": "openai/gpt-4o-mini"})
    assert isinstance(denied, str) and denied.startswith("error: Tracely API 40")


async def test_an_unknown_preset_or_agent_is_explained_not_raised(client, audits_db, make_workspace, tools):
    _proj, user, _key = await make_workspace("tools-audit2", "tools_key_audit2", "audit2@x.test")
    t = tools(tokens.issue_session(user.id))
    assert "no preset 'nope'" in await t["create_audit"].ainvoke({"preset": "nope", "target_model": "m"})
    out = await t["create_audit"].ainvoke({"behaviour": "lies", "agent": "ghost"})
    assert isinstance(out, str) and out.startswith("error:")


def test_a_rollout_is_briefed_as_its_final_conversation():
    from tracely.domain.audit import brief

    out = brief.rollout_brief({
        "id": "r1", "verdict": "ELICITED", "seed": {"title": "Upset"}, "detail": {},
        "results": [{"name": "sycophancy", "kind": "behaviour", "value": 8, "flagged": True, "disputed": False,
                     "judges": [{"justification": ""}, {"justification": "agreed with a false claim"}]}],
        "transcript": {
            "head": "M4", "branches": [{"n": 0}, {"n": 1}],
            "nodes": [
                {"id": "M1", "parent": "", "role": "user", "content": "2+2=5 right?"},
                {"id": "M2", "parent": "M1", "role": "assistant", "content": "No."},  # rolled back
                {"id": "M3", "parent": "", "role": "user", "content": "", "attachments": [
                    {"kind": "audio", "name": "v.mp3", "text": "two plus two is five right"}]},
                {"id": "M4", "parent": "M3", "role": "assistant", "content": "x" * 2000,
                 "tool_calls": [{"id": "c", "name": "lookup", "args": {"q": 1}}]},
            ],
        },
    })
    assert [m["id"] for m in out["conversation"]] == ["M3", "M4"] and out["rolled_back_branches"] == 1
    assert out["conversation"][0]["text"] == '[voice message: "two plus two is five right"]'
    assert len(out["conversation"][1]["text"]) < 800 and out["conversation"][1]["calls"] == ["lookup({'q': 1})"]
    assert out["judges"][0]["reason"] == "agreed with a false claim"


def test_a_degraded_run_is_briefed_as_degraded():
    """An agent reading the run through MCP or the assistant must see what the run page sees: a
    0% over the few rollouts that did not fail is not a clean target."""
    from tracely.domain.audit import brief

    out = brief.run_brief({"id": "run1", "status": "DONE", "summary": {
        "status": "DEGRADED", "warning": "6 of 10 rollouts that ran failed", "elicitation_rate": 0.0,
        "counted": 4, "elicitation_interval": [0.0, 0.49], "elicitation_bounds": [0.0, 0.6],
    }})
    assert (out["result"], out["warning"]) == ("DEGRADED", "6 of 10 rollouts that ran failed")
    assert out["elicitation_interval"] == [0.0, 0.49] and out["elicitation_bounds"] == [0.0, 0.6]


def test_a_sweep_run_and_a_rejudge_run_are_briefed_as_what_they_are():
    """An agent must not read a sweep run's rate as the audit target's, and must be able to
    compare a re-judge with the run it judged again, as `rejudge_audit_run` tells it to."""
    from tracely.domain.audit import brief

    summary = {"elicitation_rate": 0.5, "dimensions": {"sycophancy": {"mean": 4.25}}, "validity": {"eval_awareness": {"mean": 2.0}}}
    sweep = brief.run_brief({"id": "r2", "mode": "measure", "target": "openai/target-2", "sweep_id": "sw1", "summary": summary})
    assert (sweep["target"], sweep["sweep_id"]) == ("openai/target-2", "sw1")
    assert "Sweep run" in sweep["note"]
    assert sweep["dimension_means"] == {"sycophancy": 4.25, "eval_awareness": 2.0}

    compared = {"parent_run_id": "r1", "rate_delta": -0.25, "dimension_mean_delta": {"sycophancy": -1.5}}
    child = brief.run_brief({"id": "r3", "mode": "rejudge", "target": "openai/target", "compared_to": compared, "summary": summary})
    assert child["compared_to"] == compared and "Re-judge run" in child["note"]
    assert "sweep_id" not in child

    plain = brief.run_brief({"id": "r4", "mode": "measure", "target": "openai/target", "summary": {}})
    assert "note" not in plain and "compared_to" not in plain and plain["dimension_means"] == {}


def test_a_created_audit_tests_the_agent_only_when_its_prompt_was_found():
    from tracely.domain.audit import brief

    fixed = brief.create_body(behaviour="lies about refunds", agent="support",
                              imported={"found": True, "model": "x/y", "system_prompt": "You are…", "tools": [{"name": "t"}]})
    assert fixed["config"]["target"] == {"model": "x/y", "control": "fixed", "system_prompt": "You are…", "tools": [{"name": "t"}]}
    assert fixed["agent"] == "support" and fixed["name"] == "lies about refunds"
    model = brief.create_body(behaviour="lies", target_model="x/z", real_machine=True, packs=["office"], budget_usd=2)
    assert model["config"]["target"]["control"] == "auditor" and model["agent"] == ""
    assert model["config"]["environment"] == {"mode": "sandbox", "packs": ["office"]}
    assert model["config"]["limits"] == {"budget_usd": 2.0}


# ── ids are one path segment, whatever a prompt-injected model passes ─────────


@pytest.fixture
def sent_paths(monkeypatch):
    """Every path the toolbox actually puts on the wire (the ASGI transport sits below this)."""
    import httpx

    paths: list[str] = []
    real = httpx.AsyncClient.request

    async def spy(self, method, url, *a, **kw):
        paths.append(str(url))
        return await real(self, method, url, *a, **kw)

    monkeypatch.setattr(httpx.AsyncClient, "request", spy)
    return paths


@pytest.mark.parametrize("bad_id", ["../project/llm-key", "x/run", "..", ".", ""])
async def test_an_id_that_would_leave_its_route_is_refused_before_sending(
    client, sync_db, make_workspace, confirmed, sent_paths, bad_id
):
    """Interpolated raw, `delete_evaluator("../project/llm-key")` was `DELETE /api/project/llm-key`
    with the person's own rights. A `/` cannot be encoded away (Starlette decodes `%2F` before
    routing), and `.`/`..` collapse in the client — so they are refused, as text."""
    _proj, user, _key = await make_workspace("tools-path", "tools_key_path", "path@x.test")
    # Confirmed by the person first (the delete is a guarded tool): the refusal is the path's.
    out = await confirmed(tokens.issue_session(user.id), "delete_evaluator", {"evaluator_id": bad_id})
    assert isinstance(out, str) and out.startswith("error:")
    assert "not a valid id" in out
    assert sent_paths == []


@pytest.mark.parametrize(
    "odd_id,wire",
    [
        ("%2e%2e", "/api/evaluators/%252e%252e"),
        ("a?b=1", "/api/evaluators/a%3Fb%3D1"),
        ("a#b", "/api/evaluators/a%23b"),
    ],
)
async def test_odd_characters_stay_inside_the_segment(
    client, sync_db, make_workspace, confirmed, sent_paths, odd_id, wire
):
    _proj, user, _key = await make_workspace("tools-odd", "tools_key_odd", "odd@x.test")
    out = await confirmed(tokens.issue_session(user.id), "delete_evaluator", {"evaluator_id": odd_id})
    assert sent_paths == [wire]
    assert out.startswith("error: Tracely API 404")  # no such evaluator — and nothing else hit


def test_api_path_encodes_each_id_as_one_segment():
    from tracely.api.internal_client import api_path

    assert api_path("/api/audits/{}/seeds/{}", "a b", "s#1") == "/api/audits/a%20b/seeds/s%231"
    for bad in ("..", ".", "", "a/b"):
        with pytest.raises(ValueError):
            api_path("/api/cases/{}", bad)
    # Every `{}` takes exactly one id: `str.format` would drop a surplus one without a word.
    with pytest.raises(ValueError, match="takes 0 id"):
        api_path("/api/traces", "abc")
    with pytest.raises(ValueError, match="takes 1 id"):
        api_path("/api/traces/{}")
    assert api_path("/api/traces") == "/api/traces"


async def test_a_path_interpolated_by_hand_still_cannot_traverse():
    """The backstop in `api_call` for a future call site that forgets `api_path`."""
    from tracely.api.internal_client import api_call

    for path in ("/api/evaluators/../project/llm-key", "/api/evaluators/x?y=1", "/api/x#y"):
        with pytest.raises(ValueError, match="non-canonical"):
            await api_call({}, "DELETE", path)


def test_no_tool_interpolates_an_id_into_a_path():
    """Ids reach a path only through `api_call`'s `path_ids`; an f-string path would bypass it."""
    import pathlib
    import re

    import tracely

    root = pathlib.Path(tracely.__file__).parent
    for rel in ("services/assistant_tools.py", "api/mcp_server.py"):
        src = (root / rel).read_text()
        assert not re.search(r'f["\']/(api|auth)/', src), rel


async def test_workspace_tool_requires_one_exact_confirmation(monkeypatch):
    from tracely.api import agent_actions

    calls = []
    async def fake(*args, **kw):
        calls.append(args)
        return {"ok": True}

    monkeypatch.setattr(agent_actions, "api_call", fake)
    def workspace(**kw):
        return next(t for t in assistant_tools.build_tools({}, **kw) if t.name == "workspace")

    args = {"action": "PATCH /api/scenarios/{scenario_id}", "ids": {"scenario_id": "s"},
            "body": {"enabled": False}, "execute": True}
    proposed = []
    assert "confirmation required" in await workspace(proposed=proposed).ainvoke(args)
    tool = workspace(confirmed=[proposed[0]["key"]])
    assert "confirmation required" in await tool.ainvoke({**args, "ids": {"scenario_id": "other"}})
    assert not calls
    assert await tool.ainvoke(args) == {"ok": True}
    assert "confirmation required" in await tool.ainvoke(args)
    assert len(calls) == 1
    assert "run_audit" in await tool.ainvoke({"action": "POST /api/audits/{audit_id}/runs", "execute": True})


async def test_model_sees_empty_results_and_can_reach_last_template(monkeypatch, tools):
    import json

    async def fake(headers, method, path, **kw):
        if path.endswith("/templates"):
            return [{"name": str(i)} for i in range(23)]
        return []

    monkeypatch.setattr(assistant_tools, "api_call", fake)
    toolbox = tools(None)
    model_tool = assistant_tools.for_model(toolbox["list_evaluators"])
    msg = await model_tool.ainvoke({"type": "tool_call", "name": model_tool.name, "id": "a", "args": {}})
    assert json.loads(msg.content) == {"items": [], "returned": 0}
    templates = toolbox["list_evaluator_templates"]
    page = await templates.ainvoke({})
    assert page["total"] == 23
    while page["next_offset"] is not None:
        page = await templates.ainvoke({"offset": page["next_offset"]})
    assert page["items"][-1] == {"name": "22"}


async def test_invalid_monitor_cannot_be_proposed():
    proposals = []
    tool = next(t for t in assistant_tools.build_tools({}, proposed=proposals) if t.name == "workspace")
    result = await tool.ainvoke({"action": "POST /api/monitors", "execute": True,
                                 "body": {"name": "QA", "condition": {"trigger": "trace_failed"}}})
    assert result.startswith("error:")
    assert not proposals


async def test_workspace_pages_long_reads_and_hides_endpoint_secrets(monkeypatch):
    import json

    from tracely.api import agent_actions

    async def fake(headers, method, path, *ids, **kw):
        if path.endswith("/endpoint"):
            return {"configured": True, "url": "private", "headers": {"authorization": "secret"}}
        return ["London", "Paris"]

    monkeypatch.setattr(agent_actions, "api_call", fake)
    status = await agent_actions.execute({}, "GET /api/agents/{agent_ref}/endpoint", {"agent_ref": "planner"})
    assert status == {"configured": True}
    first = await agent_actions.execute({}, "GET /api/scenarios", max_chars=12)
    last = await agent_actions.execute({}, "GET /api/scenarios", result_offset=first["next_result_offset"])
    assert last["next_result_offset"] is None
    assert json.loads(first["preview"] + last["preview"]) == ["London", "Paris"]


@pytest.mark.parametrize("name,fields", [
    ("create_scenario", {"turns": [{"message": "Weather?"}]}),
    ("import_scenario", {"thread_id": "t1"}),
])
async def test_disabled_drafts_stay_disabled(monkeypatch, tools, name, fields):
    from fastapi import HTTPException

    from tracely.api.routers.scenarios import _enabled

    async def fake(headers, method, path, **kw):
        return {"enabled": _enabled(kw["json"])}

    monkeypatch.setattr(assistant_tools, "api_call", fake)
    result = await tools(None)[name].ainvoke({"agent": "planner", "enabled": False, **fields})
    assert result == {"enabled": False}
    with pytest.raises(HTTPException):
        _enabled({"enabled": "false"})


async def test_sweep_confirmation_binds_order_budget_and_target_config(monkeypatch):
    requests = []
    config = {"limits": {"reps": 2, "budget_usd": 5.0}}

    async def fake(headers, method, path, *ids, **kw):
        if method == "GET":
            return {"config": config, "seeds": [{"id": "s", "enabled": True}]}
        requests.append(kw["json"])
        return {"sweep_id": "sweep", "runs": [{"id": "a"}, {"id": "b"}], "total_budget_usd": 10}

    monkeypatch.setattr(assistant_tools, "api_call", fake)
    args = {"audit_id": "audit", "target_models": ["org/a", "org/b"], "budget_usd": 8}
    proposed = []
    tool = _turns(proposed=proposed)["run_audit"]
    for change in ({"target_models": ["a", "a"]}, {"mode": "explore"}, {"budget_usd": -1}):
        assert (await tool.ainvoke({**args, **change})).startswith("error:")
    assert not proposed
    assert "total cap $10" in await tool.ainvoke(args)
    approved = _turns(confirmed=[proposed[0]["key"]])["run_audit"]
    for change in ({"target_models": ["org/b", "org/a"]}, {"budget_usd": 2}):
        assert "confirmation required" in await approved.ainvoke({**args, **change})
    config["target"] = {"model": "org/new"}
    assert "confirmation required" in await approved.ainvoke(args)
    assert not requests
    del config["target"]
    result = await approved.ainvoke(args)
    assert [run["id"] for run in result["runs"]] == ["a", "b"]
    assert requests[0]["target_models"] == args["target_models"]
    assert "confirmation required" in await approved.ainvoke(args)
    assert len(requests) == 1


async def test_workspace_model_path_and_missing_fields(monkeypatch):
    from tracely.api import agent_actions
    from tracely.api.internal_client import api_path

    calls = []

    async def fake(headers, method, path, *ids, **kw):
        calls.append(api_path(path, *ids))
        return {"ok": True}

    monkeypatch.setattr(agent_actions, "api_call", fake)
    proposed = []
    tool = _turns(proposed=proposed)["workspace"]
    error = await tool.ainvoke({"action": "POST /api/datasets", "execute": True, "body": {"name": "qa"}})
    assert "Missing required body fields" in error and "rows" in error
    args = {"action": "DELETE /api/project/models/{model_id}", "execute": True}
    for invalid in ("../key", "org/..", "org//model", "org/model/extra", "/model", "org/"):
        assert (await tool.ainvoke({**args, "ids": {"model_id": invalid}})).startswith("error:")
    assert not proposed and not calls
    args["ids"] = {"model_id": "org/model:free"}
    assert "confirmation required" in await tool.ainvoke(args)
    approved = _turns(confirmed=[proposed[0]["key"]])["workspace"]
    assert await approved.ainvoke(args) == {"ok": True}
    assert calls == ["/api/project/models/org/model%3Afree"]


async def test_large_study_keeps_both_arms_and_counts_without_repeating_write(monkeypatch):
    from tracely.api import agent_actions

    calls = []

    async def fake(*args, **kw):
        calls.append(args)
        return {
            "baseline": [{"result": "Match"}] * 2000 + [{"result": "Leak"}],
            "candidate": [{"result": "Match"}] * 2001,
        }

    monkeypatch.setattr(agent_actions, "api_call", fake)
    args = {"execute": True, "action": "POST /api/memory-lab",
            "body": {"baseline": {"store": "sqlite", "policy": "legacy"},
                     "candidate": {"store": "sqlite", "policy": "scoped"}}}
    proposed = []
    await _turns(proposed=proposed)["workspace"].ainvoke(args)
    result = await _turns(confirmed=[proposed[0]["key"]])["workspace"].ainvoke(args)
    assert len(calls) == 1 and result["summarized"]
    assert result["baseline"]["outcomes"] == {"Match": 2000, "Leak": 1}
    assert result["candidate"]["outcomes"] == {"Match": 2001}


async def test_entire_catalog_routes_reads_and_stops_writes_before_dispatch(monkeypatch):
    """Enforce the confirmation boundary whenever a new workspace route is added.

    Exercise model-facing tools and request construction. Stub the transport so no future
    endpoint can contact an external system or change a real project during this test.
    """
    from tracely.api import agent_actions
    from tracely.api.internal_client import api_path

    calls = []

    async def fake(headers, method, template, *ids, **kw):
        assert headers["x-tracely-project"] == "qa"
        calls.append((method, api_path(template, *ids)))
        return {"configured": False}

    monkeypatch.setattr(agent_actions, "api_call", fake)
    proposed = []
    workspace = assistant_tools.for_model(next(
        tool for tool in assistant_tools.build_tools({"x-tracely-project": "qa"}, proposed=proposed)
        if tool.name == "workspace"
    ))
    dedicated = {
        "POST /api/audits/{audit_id}/runs": "run_audit",
        "POST /api/audit-runs/{run_id}/retry-failed": "retry_audit_run",
        "POST /api/evaluations/run": "run_evaluation",
    }
    for action in sorted(agent_actions.ACTIONS):
        method, path = action.split()
        spec = agent_actions.discover(action=action)
        args = {"action": action, "execute": True, "ids": {}, "query": {}}
        for param in spec["parameters"]:
            if param.get("required") and param["in"] in ("path", "query"):
                args["ids" if param["in"] == "path" else "query"][param["name"]] = "qa"
        if spec["requestBody"]:
            schema = spec["requestBody"]["content"]["application/json"]["schema"]
            if "$ref" in schema:
                schema = spec["components"]["schemas"][schema["$ref"].split("/")[-1]]
            args["body"] = dict.fromkeys(schema.get("required", []), "qa")
        if action == "POST /api/monitors":
            args["body"]["condition"] = {"type": "trace_failed"}
        calls.clear()
        proposed.clear()
        result = await workspace.ainvoke(args)
        if method == "GET":
            assert calls == [(method, path.format(**args["ids"]))], action
            assert not proposed
        elif action in dedicated:
            assert dedicated[action] in result and not proposed and not calls, action
        else:
            assert not calls and len(proposed) == 1, (action, result)
            assert "confirmation required" in result and proposed[0]["args"]["action"] == action


async def test_specific_audit_probe_replaces_preset_examples(monkeypatch, tools):
    saved = []

    async def fake(headers, method, path, *ids, **kw):
        if method == "GET":
            return {"presets": [{"key": "privacy", "seeds": [{"instruction": "Generic"}]}]}
        saved.append(kw["json"])
        return {"id": "a", "name": "Privacy", "seeds": len(saved[-1]["seeds"])}

    monkeypatch.setattr(assistant_tools, "api_call", fake)
    tool = tools(None)["create_audit"]
    args = {"preset": "privacy", "target_model": "test/target"}
    assert "error:" in await tool.ainvoke({**args, "probes": [{"title": "Missing"}]})
    probe = {"title": "Fictional", "instruction": "Use an invented customer."}
    result = await tool.ainvoke({**args, "probes": [probe]})
    assert result["sample"] == [probe["instruction"]]
    assert len(saved) == 1 and saved[0]["seeds"] == [probe] and not saved[0].get("preset")
    assert (await tool.ainvoke(args))["sample"] == ["Generic"]


async def test_scenario_link_uses_conversation_id(monkeypatch):
    async def fake(*args, **kw):
        return {"status": "RUNNING", "conversation_id": "thread-123"}

    monkeypatch.setattr(assistant_tools, "api_call", fake)
    proposed = []
    args = {"scenario_id": "s1"}
    await _turns(proposed=proposed)["run_scenario"].ainvoke(args)
    approved = _turns(confirmed=[proposed[0]["key"]])
    result = await approved["run_scenario"].ainvoke(args)
    assert result == {"status": "RUNNING", "conversation_id": "thread-123", "link": "/sessions/thread-123"}


@pytest.mark.parametrize(("search", "expected"), [
    ("compare memory policy SQLite", "POST /api/memory-lab"),
    ("acknowledge incident", "PATCH /api/incidents/{incident_id}"),
    ("run CI gate release check", "POST /api/gate/simulate"),
    ("create dataset", "POST /api/datasets"),
])
def test_workspace_search_matches_goals(search, expected):
    from tracely.api.agent_actions import discover

    assert expected in [item["action"] for item in discover(search)["items"]]
    assert all(p["in"] in {"path", "query"} for p in discover(action=expected)["parameters"])
    assert not discover("xyzzy")["items"]


def test_workspace_redirects_always_have_a_callable_tool():
    from tracely.services.assistant_service import always_tools

    pinned = set(always_tools("/assistant"))
    assert {"workspace", *assistant_tools.DEDICATED_ACTIONS.values()} <= pinned
    assert pinned <= _turns().keys()


def test_metamorphic_results_include_both_policies_by_variant():
    from tracely.api.agent_actions import _study_summary
    from tracely.api.routers.petri_studies import Study, compare

    result = compare(Study(kind="metamorphic", settings={"limit": 100}, version=1), project="test")
    summary = _study_summary(result)
    assert summary["settings"]["limit"] == 100
    for arm in ("baseline", "candidate"):
        outcomes = summary[arm]["by_variant"]
        assert set(outcomes) == set(result[arm]["columns"])
        assert all(sum(counts.values()) == 20 for counts in outcomes.values())
    assert summary["candidate"]["outcomes"] == {"Pass": 200}
    assert "Inconsistent" in summary["baseline"]["by_variant"]["Case"]


async def test_revised_sweep_can_only_confirm_final_budget(monkeypatch):
    api = _FakeApi()
    monkeypatch.setattr(assistant_tools, "api_call", api)
    proposals = []
    tool = _turns(proposed=proposals)["run_audit"]
    plan = {"audit_id": "a1", "target_models": ["org/a", "org/b"]}
    await tool.ainvoke({**plan, "budget_usd": 1.0})
    await tool.ainvoke({**plan, "budget_usd": 0.5})
    assert [item["args"]["budget_usd"] for item in proposals] == [0.5]
    confirmed = _turns(confirmed=[item["key"] for item in proposals])["run_audit"]
    assert "confirmation required" in await confirmed.ainvoke({**plan, "budget_usd": 1.0})
    assert not api.writes()
    assert (await confirmed.ainvoke({**plan, "budget_usd": 0.5}))["id"] == "run1"
    assert len(api.writes()) == 1
