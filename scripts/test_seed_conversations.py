"""Exercise the demo senders through OTLP without writing to a workspace."""

import json
import runpy
import time
from pathlib import Path
from types import SimpleNamespace

import dotenv
import pytest
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import send_test_trace
import tracely_sdk as sdk
from tracely.otel import parse_otlp_traces

EXAMPLES = Path(__file__).resolve().parents[1] / "sdk" / "examples"


@pytest.fixture
def capture(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(sdk.TracelyContextSpanProcessor())
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(sdk, "init", lambda **kw: None)
    monkeypatch.setattr(sdk, "_provider", provider)
    monkeypatch.setattr(sdk, "_tracer", provider.get_tracer("tracely-sdk"))
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **kw: None)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    monkeypatch.syspath_prepend(str(EXAMPLES))

    def run(name):
        exporter.clear()
        runpy.run_path(str(EXAMPLES / name), run_name="__main__")
        data = encode_spans(exporter.get_finished_spans()).SerializeToString()
        return parse_otlp_traces(data, "demo")

    yield run
    provider.shutdown()


def content(message):
    body = message["content"]
    if isinstance(body, list) and len(body) == 1 and body[0]["type"] == "text":
        return body[0]["text"]
    return body


@pytest.mark.parametrize("name", ["seed_conversations.py", "seed_multiturn.py"])
def test_all_followups_include_prior_exchanges(capture, name):
    rows = capture(name)
    roots = {(r["conversation_id"], r["turn_index"]): r for r in rows if r["is_app_root"]}
    assert len(roots) == sum(r["is_app_root"] for r in rows)
    assert max(index for _, index in roots) >= 2
    by_trace = {root["trace_id"]: key for key, root in roots.items()}
    for row in rows:
        assert (row["conversation_id"], row["turn_index"]) == by_trace[row["trace_id"]]
    for r in rows:
        if r["type"] != "GENERATION":
            continue
        thread, turn = r["conversation_id"], r["turn_index"]
        messages = json.loads(r["input"])
        assert messages[0]["role"] == "system" and content(messages[0])
        expected = []
        for i in range(turn):
            root = roots[thread, i]
            for field in ("input", "output"):
                msg = json.loads(root[field])
                expected.append((msg["role"], content(msg)))
        assert [(m["role"], content(m)) for m in messages[1 : 1 + len(expected)]] == expected
        assert messages[1 + len(expected)]["role"] == "user"
    if name == "seed_multiturn.py":
        assert {r["conversation_id"] for r in capture(name)}.isdisjoint(t for t, _ in roots)
    else:
        assert len([t for t, _ in roots if t.startswith("weather-")]) == 3


def test_weather_probes_are_independent(monkeypatch):
    payloads = []

    def collect(request):
        payloads.append(parse_otlp_traces(request.data, "demo"))
        return SimpleNamespace(status=200)

    monkeypatch.setattr(send_test_trace.urllib.request, "urlopen", collect)
    for flag in ("TRACELY_FRESH", "RANDOM", "FIXED", "SILENT", "HALLUCINATE"):
        monkeypatch.delenv(flag, raising=False)
    for flag in (None, None, "SILENT", "FIXED", "HALLUCINATE"):
        with monkeypatch.context() as patch:
            if flag:
                patch.setenv(flag, "1")
            send_test_trace.main()
    assert len({rows[0]["conversation_id"] for rows in payloads}) == len(payloads)
    for rows in payloads:
        assert {r["conversation_id"] for r in rows} == {rows[0]["conversation_id"]}
        assert len({r["trace_id"] for r in rows}) == 1
    assert not any(r["type"] == "TOOL" for r in payloads[2])
    assert any(r["type"] == "TOOL" and r["level"] != "ERROR" for r in payloads[3])


@pytest.mark.parametrize("name", ["seed_handler.py", "seed_multicall.py"])
def test_timeouts_dont_return_temperatures(capture, name):
    rows = capture(name)
    failures = [r for r in rows if r["type"] == "TOOL" and r["level"] == "ERROR"]
    assert len(failures) == 1
    assert "timeout" in json.loads(failures[0]["output"])["error"]


def test_specialist_instructions_match_catalog(capture):
    rows = capture("seed_conversations.py")
    prompts = {}
    for row in rows:
        for agent in json.loads(row["metadata"].get("tracely.agents", "[]")):
            assert agent["system_prompt"]
            prompts[row["conversation_id"], agent["name"]] = agent["system_prompt"]
    assert prompts
    for row in rows:
        prompt = prompts.get((row["conversation_id"], row["agent_slug"]))
        if row["type"] == "GENERATION" and prompt:
            assert json.loads(row["input"])[0]["content"].startswith(prompt)
