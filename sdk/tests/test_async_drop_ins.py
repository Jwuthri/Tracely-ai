"""The async drop-in clients, driven through the real provider classes.

`create` on `AsyncOpenAI` and `AsyncAnthropic` is an async method behind a plain decorator, so it
was taken for a sync one: a plain call recorded no output or usage, and `await` on a streamed one
raised `TypeError`.
"""

from __future__ import annotations

import json

import pytest
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import tracely_sdk as tracely

httpx = pytest.importorskip("httpx")
pytest.importorskip("openai")
pytest.importorskip("anthropic")

OPENAI_REPLY = {
    "id": "x", "object": "chat.completion", "created": 1, "model": "gpt-4o",
    "choices": [{"index": 0, "finish_reason": "stop",
                 "message": {"role": "assistant", "content": "hello"}}],
    "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
}
OPENAI_CHUNK = {
    "id": "x", "object": "chat.completion.chunk", "created": 1, "model": "gpt-4o",
    "choices": [{"index": 0, "delta": {"content": "hello"}, "finish_reason": None}],
}
ANTHROPIC_REPLY = {
    "id": "m", "type": "message", "role": "assistant", "model": "claude",
    "content": [{"type": "text", "text": "hello"}], "stop_reason": "end_turn",
    "stop_sequence": None, "usage": {"input_tokens": 3, "output_tokens": 1},
}
ANTHROPIC_EVENT = {
    "type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hello"},
}


@pytest.fixture(scope="module")
def _module_exporter() -> InMemorySpanExporter:
    tracely.init(env="prod", instrument=False)  # builds the global provider (once)
    exp = InMemorySpanExporter()
    tracely._provider.add_span_processor(SimpleSpanProcessor(exp))
    return exp


@pytest.fixture
def exporter(_module_exporter: InMemorySpanExporter) -> InMemorySpanExporter:
    _module_exporter.clear()
    return _module_exporter


def _http(reply: dict, event: dict) -> httpx.AsyncClient:
    """Answers `stream=True` with one SSE event and everything else with `reply`."""

    def handler(req: httpx.Request) -> httpx.Response:
        if not json.loads(req.content).get("stream"):
            return httpx.Response(200, json=reply)
        name = f"event: {event['type']}\n" if "type" in event else ""
        body = f"{name}data: {json.dumps(event)}\n\n"
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=body.encode()
        )

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _create(provider: str):
    if provider == "openai":
        from tracely_sdk.openai import AsyncOpenAI

        client = AsyncOpenAI(api_key="fake", http_client=_http(OPENAI_REPLY, OPENAI_CHUNK))
        return client.chat.completions.create
    from tracely_sdk.anthropic import AsyncAnthropic

    client = AsyncAnthropic(api_key="fake", http_client=_http(ANTHROPIC_REPLY, ANTHROPIC_EVENT))
    return client.messages.create


def _llm_span(exporter: InMemorySpanExporter):
    """The drop-in's own span: an instrumentor another test turned on may add a second one."""
    [span] = [s for s in exporter.get_finished_spans() if "tracely.input" in s.attributes]
    return span


MESSAGES = [{"role": "user", "content": "hi"}]


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
async def test_async_call_records_output_and_usage(provider: str, exporter) -> None:
    await _create(provider)(model="m", max_tokens=8, messages=MESSAGES)
    attrs = _llm_span(exporter).attributes
    assert "hello" in attrs["tracely.output"]
    assert attrs["gen_ai.usage.input_tokens"] == 3
    assert attrs["gen_ai.usage.output_tokens"] == 1


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
async def test_async_stream_can_be_awaited_and_is_recorded(provider: str, exporter) -> None:
    stream = await _create(provider)(model="m", max_tokens=8, messages=MESSAGES, stream=True)
    events = [e async for e in stream]
    assert len(events) == 1
    assert json.loads(_llm_span(exporter).attributes["tracely.output"])["content"] == "hello"
