"""The TypeScript SDK, end to end up to the event rows: `sdk-js/test/capture.json` is the exact
OTLP/JSON that SDK sends (its own tests fail when the file is stale), read here by the real parser
and span mapper."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tracely.otel.parser import decode_request, parse_otlp_traces_json

CAPTURE = Path(__file__).parents[2] / "sdk-js" / "test" / "capture.json"


@pytest.fixture(scope="module")
def bodies() -> list[dict]:
    return json.loads(CAPTURE.read_text())


@pytest.fixture(scope="module")
def events(bodies) -> list[dict]:
    return [e for b in bodies for e in parse_otlp_traces_json(json.dumps(b).encode(), "p1")]


def _turn(events: list[dict], index: int) -> dict[str, dict]:
    turn = [e for e in events if e["turn_index"] == index]
    assert len({e["trace_id"] for e in turn}) == 1
    return {e["name"]: e for e in turn}


def test_ids_survive_the_json_decoding(bodies, events):
    """Hex that is not exactly the spec length is read as base64, without an error."""
    sent = [s for b in bodies for rs in b["resourceSpans"] for ss in rs["scopeSpans"] for s in ss["spans"]]
    assert sent
    assert [(s["traceId"], s["spanId"], s.get("parentSpanId", "")) for s in sent] == [
        (e["trace_id"], e["span_id"], e["parent_span_id"]) for e in events
    ]
    for b in bodies:
        for rs in decode_request(json.dumps(b).encode(), "application/json").resource_spans:
            for span in rs.scope_spans[0].spans:
                assert (len(span.trace_id), len(span.span_id)) == (16, 8)


def test_every_span_carries_the_run(events):
    for e in events:
        assert e["env"] == "staging"  # `tracely.env`, the one the product filters on
        assert e["agent_slug"] == "trip-planner"
        assert e["conversation_id"] == e["session_id"] == "conv-1"
        assert e["user_id"] == "u_7"
        assert e["metadata"]["tracely.metadata.plan"] == "pro"
        assert e["service_name"] == "travel"
        assert e["start_time"] <= e["end_time"]


def test_openai_anthropic_and_tools(events):
    turn = _turn(events, 0)
    root = turn["planner"]
    assert (root["type"], root["parent_span_id"], root["is_app_root"]) == ("AGENT", "", True)
    assert root["input"] == "Plan a trip to Oslo"
    assert root["output"] == "Pack a coat 🧥"
    children = {n: e for n, e in turn.items() if n != "planner"}
    assert set(children) == {"gpt-5.4-mini", "get_weather", "claude-sonnet-5-6", "book_hotel"}
    assert {e["parent_span_id"] for e in children.values()} == {root["span_id"]}
    assert not any(e["is_app_root"] for e in children.values())

    gpt = turn["gpt-5.4-mini"]
    assert (gpt["type"], gpt["model_id"]) == ("GENERATION", "gpt-5.4-mini")
    assert gpt["usage_details"] == {"input": 20, "output": 9}
    assert json.loads(gpt["input"]) == [{"role": "user", "content": "Weather in Oslo?"}]
    assert json.loads(gpt["output"])["content"] == "Hello"
    assert gpt["tool_call_names"] == ["get_weather"]
    assert gpt["start_time"] <= gpt["completion_start_time"] <= gpt["end_time"]

    claude = turn["claude-sonnet-5-6"]
    assert (claude["type"], claude["model_id"]) == ("GENERATION", "claude-sonnet-5-6")
    assert claude["usage_details"] == {"input": 42, "output": 7}  # cached tokens included, once
    assert claude["metadata"]["tracely.usage.cache_read_tokens"] == "30"
    assert [m["role"] for m in json.loads(claude["input"])] == ["system", "user"]
    assert claude["tool_call_names"] == ["get_weather"]

    weather = turn["get_weather"]
    assert weather["type"] == "TOOL"
    assert json.loads(weather["input"]) == {"city": "Oslo"}
    assert json.loads(weather["output"]) == {"city": "Oslo", "temp_c": 3}

    failed = turn["book_hotel"]
    assert (failed["level"], failed["status_message"]) == ("ERROR", "no rooms left")
    assert {e["level"] for n, e in turn.items() if n != "book_hotel"} == {"DEFAULT"}


def test_ai_sdk_7(events):
    turn = [e for e in events if e["turn_index"] == 1]
    by_id = {e["span_id"]: e for e in turn}
    (root,) = (e for e in turn if not e["parent_span_id"])
    assert root["type"] == "AGENT"
    gens = [e for e in turn if e["type"] == "GENERATION"]
    assert len(gens) == 2
    for g in gens:
        assert g["model_id"] == "gpt-5.4-mini"
        assert by_id[g["parent_span_id"]]["parent_span_id"] == root["span_id"]
        assert json.loads(g["input"])[0]["role"] == "system"
    # The agent span repeats its children's total. Summing the trace must count it once.
    assert sum(sum(e["usage_details"].values()) for e in turn) == 2 * (10 + 5)
    assert gens[0]["tool_call_names"] == ["get_forecast"]
    (tool,) = (e for e in turn if e["type"] == "TOOL")
    assert tool["name"] == "get_forecast"
    assert json.loads(tool["input"]) == {"city": "Oslo"}
    assert json.loads(tool["output"]) == {"city": "Oslo", "temp_c": 3}


def test_ai_sdk_7_without_our_sdk_counts_tokens_once(bodies):
    """Another exporter does not declare the agent span's type, which our SDK does."""
    total = 0
    for b in json.loads(json.dumps(bodies)):
        for s in b["resourceSpans"][0]["scopeSpans"][0]["spans"]:
            s["attributes"] = [a for a in s["attributes"] if a["key"] != "tracely.observation.type"]
        events = parse_otlp_traces_json(json.dumps(b).encode(), "p1")
        total += sum(sum(e["usage_details"].values()) for e in events if e["turn_index"] == 1)
    assert total == 2 * (10 + 5)


def test_ai_sdk_stream_read_outside_the_run(events):
    (gen,) = (e for e in events if e["turn_index"] == 2 and e["type"] == "GENERATION")
    assert "Take a coat" in gen["output"]
    assert gen["usage_details"] == {"input": 10, "output": 5}
