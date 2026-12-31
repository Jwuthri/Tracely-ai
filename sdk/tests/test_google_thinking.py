"""Google GenAI drop-in tracing must preserve Gemini thinking parts as thinking blocks."""

from __future__ import annotations

import json
import sys
import types
from types import SimpleNamespace

import pytest
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import tracely_sdk as tracely
from tracely.otel import events_from_request
from tracely.otel.messages import _normalize_content


@pytest.fixture(scope="module")
def exporter():
    tracely.init(env="prod", instrument=False)
    exp = InMemorySpanExporter()
    tracely._provider.add_span_processor(SimpleSpanProcessor(exp))
    return exp


def _load_wrap_google(monkeypatch):
    """Import tracely_sdk.google with a stub google.genai module if the optional SDK isn't installed."""
    try:
        from tracely_sdk.google import wrap_google

        return wrap_google
    except ImportError:
        google_mod = types.ModuleType("google")
        genai_mod = types.ModuleType("google.genai")
        google_mod.genai = genai_mod
        monkeypatch.setitem(sys.modules, "google", google_mod)
        monkeypatch.setitem(sys.modules, "google.genai", genai_mod)
        sys.modules.pop("tracely_sdk.google", None)
        from tracely_sdk.google import wrap_google

        return wrap_google


@pytest.mark.parametrize("is_async", [False, True])
async def test_google_dropin_preserves_thinking_parts(exporter, monkeypatch, is_async):
    wrap_google = _load_wrap_google(monkeypatch)

    thought_part = SimpleNamespace(text="Let me check the return policy.", thought=True, function_call=None)
    answer_part = SimpleNamespace(text="You can return it within 30 days.", thought=False, function_call=None)
    fc_part = SimpleNamespace(
        text=None,
        thought=False,
        function_call=SimpleNamespace(name="lookup_order", args={"order_id": "A1"}),
    )
    response = SimpleNamespace(
        candidates=[
            SimpleNamespace(
                content=SimpleNamespace(parts=[thought_part, answer_part, fc_part]),
                finish_reason="STOP",
            )
        ],
        usage_metadata=SimpleNamespace(
            prompt_token_count=20,
            candidates_token_count=15,
            thoughts_token_count=40,
            cached_content_token_count=None,
        ),
    )

    def generate_content(**kwargs):
        return response

    async def agenerate_content(**kwargs):
        return response

    if is_async:
        client = SimpleNamespace(
            models=SimpleNamespace(generate_content=generate_content),
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=agenerate_content)),
        )
    else:
        client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))

    wrap_google(client)

    exporter.clear()
    if is_async:
        result = await client.aio.models.generate_content(model="gemini-2.5-pro", contents="hi")
    else:
        result = client.models.generate_content(model="gemini-2.5-pro", contents="hi")
    assert result is response

    spans = [
        s for s in exporter.get_finished_spans() if s.instrumentation_scope.name == "tracely-sdk"
    ]
    assert len(spans) == 1
    event = events_from_request(encode_spans(spans), "p")[0]
    blocks = json.loads(event["output"])["content"]
    assert blocks == [
        {"type": "thinking", "thinking": "Let me check the return policy."},
        {"type": "text", "text": "You can return it within 30 days."},
        {"type": "function_call", "name": "lookup_order", "args": {"order_id": "A1"}},
    ]
    assert _normalize_content(blocks)[0] == {
        "type": "thinking",
        "text": "Let me check the return policy.",
    }
    assert event["tool_call_names"] == ["lookup_order"]
    assert event["usage_details"] == {"input": 20, "output": 55}
    assert spans[0].attributes["gen_ai.usage.reasoning_tokens"] == 40
