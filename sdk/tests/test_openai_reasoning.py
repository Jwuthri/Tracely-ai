"""Non-streaming OpenAI-compatible responses should preserve reasoning text."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("openai")
from openai.types.chat import ChatCompletion

import tracely_sdk as tracely
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from tracely.otel import events_from_request
from tracely_sdk.openai import wrap_openai


@pytest.fixture(scope="module")
def exporter():
    tracely.init(env="prod", instrument=False)
    exp = InMemorySpanExporter()
    tracely._provider.add_span_processor(SimpleSpanProcessor(exp))
    return exp


@pytest.mark.parametrize("field", ["reasoning_content", "reasoning"])
@pytest.mark.parametrize("is_async", [False, True])
async def test_openai_dropin_captures_nonstreaming_reasoning(exporter, field, is_async):
    response = ChatCompletion.model_validate(
        {
            "id": "chatcmpl_reason",
            "object": "chat.completion",
            "created": 0,
            "model": "deepseek/deepseek-r1",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": "42",
                        field: "Step 1: compute 6 * 7.",
                    },
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18},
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
        result = await completions.create(model="deepseek/deepseek-r1", messages=[])
    else:
        result = completions.create(model="deepseek/deepseek-r1", messages=[])
    assert result is response

    spans = [
        s for s in exporter.get_finished_spans() if s.instrumentation_scope.name == "tracely-sdk"
    ]
    assert len(spans) == 1
    event = events_from_request(encode_spans(spans), "p")[0]
    payload = json.loads(event["output"])
    assert payload["content"] == "42"
    assert payload["reasoning"] == "Step 1: compute 6 * 7."
