"""Anthropic drop-in tracing must preserve thinking and server_tool_use blocks."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("anthropic")
from anthropic.types import Message
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import tracely_sdk as tracely
from tracely.otel import events_from_request
from tracely.otel.tool_enrichment import _extract_tool_calls
from tracely_sdk.anthropic import wrap_anthropic


@pytest.fixture(scope="module")
def exporter():
    tracely.init(env="prod", instrument=False)
    exp = InMemorySpanExporter()
    tracely._provider.add_span_processor(SimpleSpanProcessor(exp))
    return exp


@pytest.mark.parametrize("is_async", [False, True])
async def test_anthropic_dropin_preserves_thinking_and_server_tool_use_blocks(exporter, is_async):
    response = Message.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-4-5",
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "content": [
                {
                    "type": "thinking",
                    "thinking": "Let me search first.",
                    "signature": "sig_1",
                },
                {
                    "type": "server_tool_use",
                    "id": "srvtoolu_1",
                    "name": "web_search",
                    "input": {"query": "tracely"},
                },
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "lookup",
                    "input": {"id": 1},
                },
                {
                    "type": "text",
                    "text": "Found it.",
                },
            ],
            "usage": {"input_tokens": 12, "output_tokens": 8},
        }
    )

    def create(**kwargs):
        return response

    async def acreate(**kwargs):
        return response

    messages = SimpleNamespace(create=acreate if is_async else create)
    client = SimpleNamespace(messages=messages)
    wrap_anthropic(client)

    exporter.clear()
    if is_async:
        result = await messages.create(model="claude-sonnet-4-5", max_tokens=128, messages=[])
    else:
        result = messages.create(model="claude-sonnet-4-5", max_tokens=128, messages=[])
    assert result is response

    spans = [
        s for s in exporter.get_finished_spans() if s.instrumentation_scope.name == "tracely-sdk"
    ]
    assert len(spans) == 1
    event = events_from_request(encode_spans(spans), "p")[0]
    assert event["output"] is not None
    blocks = json.loads(event["output"])["content"]
    assert blocks == [
        {"type": "thinking", "thinking": "Let me search first."},
        {
            "type": "server_tool_use",
            "id": "srvtoolu_1",
            "name": "web_search",
            "input": {"query": "tracely"},
        },
        {
            "type": "tool_use",
            "id": "toolu_1",
            "name": "lookup",
            "input": {"id": 1},
        },
        {"type": "text", "text": "Found it."},
    ]
    assert event["tool_call_names"] == ["web_search", "lookup"]
    assert event["usage_details"] == {"input": 12, "output": 8}


def test_extract_tool_calls_reads_anthropic_server_tool_use():
    output = json.dumps(
        {
            "role": "assistant",
            "content": [
                {
                    "type": "server_tool_use",
                    "id": "srvtoolu_1",
                    "name": "web_search",
                    "input": {"query": "tracely"},
                }
            ],
        }
    )
    assert _extract_tool_calls(output) == [
        {"id": "srvtoolu_1", "name": "web_search", "args": {"query": "tracely"}}
    ]
