"""Offline checks for both the workspace entry point and its actual OTLP payloads."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
import json

import pytest

import seed_demo
import seed_history
from tracely.domain.traces.spans import failure_facts
from tracely.otel import parse_otlp_traces

NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)


@pytest.fixture(scope="module")
def rows():
    events = []
    seen_threads = set()
    for batch in seed_history.batches(int(NOW.timestamp()) * 10**9):
        payload = batch.SerializeToString()
        assert len(payload) < 1_000_000
        spans = parse_otlp_traces(payload, "new-workspace")
        threads = {s["conversation_id"] for s in spans}
        assert threads.isdisjoint(seen_threads)
        seen_threads.update(threads)
        events.extend(spans)
    return events


def test_history_is_labeled_recent_and_diverse(rows):
    assert all(r["metadata"]["tracely.sample"] == "true" for r in rows)
    assert all(NOW - timedelta(days=7) < r["start_time"] < r["end_time"] <= NOW for r in rows)
    roots = [r for r in rows if r["is_app_root"]]
    assert len(roots) >= 120
    assert len({r["conversation_id"] for r in roots}) >= 70
    assert len({r["tenant_slug"] for r in roots}) >= 18
    assert len({r["input"] for r in roots if not r["turn_index"]}) == len(
        {r["conversation_id"] for r in roots}
    )
    assert {(NOW - r["start_time"]).days for r in roots} == set(range(7))
    assert {
        "AGENT",
        "DELEGATE",
        "SKILL",
        "CHAIN",
        "TOOL",
        "EMBEDDING",
        "RETRIEVER",
        "GUARDRAIL",
        "EVENT",
        "EVALUATOR",
    } <= {r["type"] for r in rows}
    generations = [r for r in rows if r["type"] == "GENERATION"]
    assert len({r["model_id"] for r in generations}) >= 5
    assert {"gen_ai/structured", "gen_ai/legacy", "openinference"} <= {
        r["metadata"]["tracely.otel.gen_ai_convention"] for r in generations
    }
    assert all(r["start_time"] < r["completion_start_time"] < r["end_time"] for r in generations)
    assert all(r["input"] and r["output"] for r in rows)
    assert any(r["level"] == "ERROR" for r in rows)
    assert any(r["name"] == "retry" for r in rows)
    assert any("data:image/" in r["input"] for r in roots)
    assert any("input_file" in r["input"] for r in roots)
    assert any("audio/wav" in r["input"] for r in roots)
    assert any("|---" in r["output"] for r in roots)
    assert any("```sql" in r["output"] for r in roots)
    assert any(isinstance(json.loads(r["output"])["content"], dict) for r in roots)


def test_threads_and_nested_steps_are_consistent(rows):
    by_trace = defaultdict(list)
    threads = defaultdict(list)
    for row in rows:
        by_trace[row["trace_id"]].append(row)
        if row["is_app_root"]:
            threads[row["conversation_id"]].append(row)
    for trace in by_trace.values():
        assert sum(s["is_app_root"] for s in trace) == 1
        assert not failure_facts(trace).missing_tools
        spans = {s["span_id"]: s for s in trace}
        assert len(spans) == len(trace)
        for step in trace:
            if step["parent_span_id"]:
                parent = spans[step["parent_span_id"]]
                assert (
                    parent["start_time"]
                    < step["start_time"]
                    < step["end_time"]
                    < parent["end_time"]
                )
            if step["type"] == "DELEGATE":
                assert step["caller_agent_id"] == step["tenant_slug"]
                assert any(
                    s["parent_span_id"] == step["span_id"]
                    and s["agent_slug"] == step["callee_agent_id"]
                    for s in trace
                )
    for turns in threads.values():
        assert len({r["tenant_slug"] for r in turns}) == 1
        assert [r["turn_index"] for r in turns] == list(range(len(turns)))
        assert all(a["end_time"] < b["start_time"] for a, b in zip(turns, turns[1:]))
        assert (
            json.loads(turns[0]["metadata"]["tracely.agents"])[0]["name"] == turns[0]["tenant_slug"]
        )


@pytest.mark.parametrize(
    ("reply", "force", "expected"),
    [
        ((200, []), False, True),
        ((200, {"items": []}), False, True),
        ((200, [{"id": "existing"}]), False, False),
        ((200, {"items": [{"id": "existing"}]}), False, False),
        ((503, None), False, False),
        ((200, [{"id": "existing"}]), True, True),
    ],
)
def test_seed_once_for_all_sources(monkeypatch, reply, force, expected):
    launched = []
    monkeypatch.setattr(seed_demo, "FORCE", force)
    monkeypatch.setattr(seed_demo, "_req", lambda *args: reply)
    monkeypatch.setattr(seed_demo, "_run_script", lambda path: launched.append(path.name) or 0)
    seed_demo._seed_conversations()
    assert launched == (["seed_history.py", "seed_media.py", "seed_conversations.py"] if expected else [])


def test_children_keep_workspace_destination_and_sample_marker(monkeypatch):
    from subprocess import CompletedProcess

    def capture(args, env, check):
        assert env["TRACELY_API"] == "http://workspace.test"
        assert env["TRACELY_KEY"] == "workspace-key"
        assert env["TRACELY_SAMPLE"] == "1"
        assert env["PYTHON_DOTENV_DISABLED"] == "1"
        return CompletedProcess(args, 0)

    monkeypatch.setattr(seed_demo, "API", "http://workspace.test")
    monkeypatch.setattr(seed_demo, "KEY", "workspace-key")
    monkeypatch.setattr(seed_demo.subprocess, "run", capture)
    assert seed_demo._run_script(seed_demo._HERE.with_name("seed_history.py")) == 0
