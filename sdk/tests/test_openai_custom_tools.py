"""OpenAI custom tool calls must not discard the recorded response or token usage."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("openai")
from openai.types.chat import ChatCompletion

import tracely_sdk as tracely
from tracely.otel import events_from_request
from tracely_sdk.openai import wrap_openai
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

CUSTOM = {
    "id": "call_sql",
    "type": "custom",
    "custom": {"name": "sql", "input": "select 1"},
}
FUNCTION = {
    "id": "call_lookup",
    "type": "function",
    "function": {"name": "lookup", "arguments": '{"id": 1}'},
}


@pytest.fixture(scope="module")
def exporter():
    tracely.init(env="prod", instrument=False)
    exp = InMemorySpanExporter()
    tracely._provider.add_span_processor(SimpleSpanProcessor(exp))
    return exp


@pytest.mark.parametrize(
    "tool_calls", [[CUSTOM], [FUNCTION, CUSTOM], [FUNCTION]], ids=["custom", "mixed", "function"]
)
@pytest.mark.parametrize("reasoning_tokens", [3, 0, None])
@pytest.mark.parametrize("is_async", [False, True])
async def test_openai_dropin_records_custom_tool_calls(
    exporter, tool_calls, is_async, reasoning_tokens
):
    usage: dict[str, object] = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    if reasoning_tokens is not None:
        usage["completion_tokens_details"] = {"reasoning_tokens": reasoning_tokens}
    response = ChatCompletion.model_validate(
        {
            "id": "chatcmpl_1",
            "object": "chat.completion",
            "created": 0,
            "model": "gpt-5",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {"role": "assistant", "content": None, "tool_calls": tool_calls},
                }
            ],
            "usage": usage,
        }
    )

    def create(**kwargs):
        return response

    async def acreate(**kwargs):
        return response

    completions = SimpleNamespace(create=acreate if is_async else create)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    wrap_openai(client)

    exporter.clear()
    if is_async:
        result = await completions.create(model="gpt-5", messages=[])
    else:
        result = completions.create(model="gpt-5", messages=[])
    assert result is response

    spans = [
        s for s in exporter.get_finished_spans() if s.instrumentation_scope.name == "tracely-sdk"
    ]
    assert len(spans) == 1
    event = events_from_request(encode_spans(spans), "p")[0]
    expected = [tc[tc["type"]]["name"] for tc in tool_calls]
    assert event["output"] is not None
    expected_calls = [
        {
            "id": "call_sql",
            "type": "function",
            "function": {"name": "sql", "arguments": "select 1"},
        }
        if tc is CUSTOM
        else FUNCTION
        for tc in tool_calls
    ]
    assert json.loads(event["output"])["tool_calls"] == expected_calls
    assert event["tool_call_names"] == expected
    assert event["usage_details"] == {"input": 10, "output": 5}
    if reasoning_tokens is None:
        assert "gen_ai.usage.reasoning_tokens" not in event["metadata"]
    else:
        assert event["metadata"]["gen_ai.usage.reasoning_tokens"] == str(reasoning_tokens)
