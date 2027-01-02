"""A client wrapped by a drop-in must be replayable whenever it was wrapped.

`tracely replay --entrypoint` imports the agent module — and its module-level
`client = wrap_openai(OpenAI())` — before the first `fixtures()` block installs the class patches.
Real provider clients on `httpx.MockTransport`, so "went live" is a counted request.
"""

from __future__ import annotations

import inspect
import json
from typing import Any

import httpx
import pytest
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import tracely_sdk as tracely

MESSAGES = [{"role": "user", "content": "hi"}]
CHAT = {
    "id": "c1",
    "object": "chat.completion",
    "created": 1,
    "model": "m",
    "choices": [
        {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "live"}}
    ],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}
CLAUDE = {
    "id": "m1",
    "type": "message",
    "role": "assistant",
    "model": "m",
    "content": [{"type": "text", "text": "live"}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {"input_tokens": 1, "output_tokens": 1},
}
GEMINI = {
    "candidates": [
        {"content": {"role": "model", "parts": [{"text": "live"}]}, "finishReason": "STOP"}
    ]
}


def _openai(sync: httpx.Client, aio: httpx.AsyncClient, is_async: bool) -> tuple:
    openai = pytest.importorskip("openai")
    from tracely_sdk.openai import wrap_openai

    client = (
        openai.AsyncOpenAI(api_key="k", http_client=aio)
        if is_async
        else openai.OpenAI(api_key="k", http_client=sync)
    )
    wrap_openai(client)
    return (
        lambda **k: client.chat.completions.create(model="m", messages=MESSAGES, **k),
        lambda r: r.choices[0].message.content,
    )


def _anthropic(sync: httpx.Client, aio: httpx.AsyncClient, is_async: bool) -> tuple:
    anthropic = pytest.importorskip("anthropic")
    from tracely_sdk.anthropic import wrap_anthropic

    client = (
        anthropic.AsyncAnthropic(api_key="k", http_client=aio)
        if is_async
        else anthropic.Anthropic(api_key="k", http_client=sync)
    )
    wrap_anthropic(client)
    return (
        lambda **k: client.messages.create(model="m", max_tokens=9, messages=MESSAGES, **k),
        lambda r: r.content[0].text,
    )


def _gemini_client(sync: httpx.Client, aio: httpx.AsyncClient) -> Any:
    genai = pytest.importorskip("google.genai")
    return genai.Client(api_key="k", http_options={"httpx_client": sync, "httpx_async_client": aio})


def _google(sync: httpx.Client, aio: httpx.AsyncClient, is_async: bool) -> tuple:
    client = _gemini_client(sync, aio)
    from tracely_sdk.google import wrap_google

    wrap_google(client)
    models = client.aio.models if is_async else client.models
    return lambda **k: models.generate_content(model="m", contents="hi", **k), lambda r: r.text


def _mistral(sync: httpx.Client, aio: httpx.AsyncClient, is_async: bool) -> tuple:
    pytest.importorskip("mistralai")
    from tracely_sdk.mistral import Mistral

    client = Mistral(api_key="k", client=sync, async_client=aio)
    call = client.chat.complete_async if is_async else client.chat.complete
    return (
        lambda **k: call(model="m", messages=MESSAGES, **k),
        lambda r: r.choices[0].message.content,
    )


PROVIDERS = {"openai": _openai, "anthropic": _anthropic, "google": _google, "mistral": _mistral}


@pytest.fixture(scope="module")
def exporter() -> InMemorySpanExporter:
    exp = InMemorySpanExporter()
    tracely.init(env="test", instrument=False)
    from opentelemetry import trace

    trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(exp))  # type: ignore[attr-defined]
    return exp


@pytest.fixture(autouse=True)
def _unpatched_classes(monkeypatch: pytest.MonkeyPatch, exporter: InMemorySpanExporter) -> None:
    """Class patches outlive the test that installed them; start each test as a fresh process does."""
    targets: list[tuple[Any, str]] = []
    try:
        from openai.resources.chat.completions import AsyncCompletions, Completions

        targets += [(c, n) for c in (Completions, AsyncCompletions) for n in ("create", "stream")]
    except ImportError:
        pass
    try:
        from anthropic.resources.messages import AsyncMessages, Messages

        targets += [(c, n) for c in (Messages, AsyncMessages) for n in ("create", "stream")]
    except ImportError:
        pass
    try:
        from google.genai.models import AsyncModels, Models

        names = ("generate_content", "generate_content_stream")
        targets += [(c, n) for c in (Models, AsyncModels) for n in names]
    except ImportError:
        pass
    try:
        from mistralai.client.chat import Chat

        targets += [(Chat, n) for n in ("complete", "complete_async", "stream", "stream_async")]
    except ImportError:
        pass
    for cls, name in targets:
        fn = inspect.getattr_static(cls, name)
        while getattr(fn, "_tracely_replay", False):
            fn = fn.__wrapped__
        monkeypatch.setattr(cls, name, fn)
    exporter.clear()


@pytest.fixture
def http() -> tuple[httpx.Client, httpx.AsyncClient, list[str]]:
    hits: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        hits.append(path)
        if "streamGenerateContent" in path:
            return httpx.Response(
                200,
                text=f"data: {json.dumps(GEMINI)}\n\n",
                headers={"content-type": "text/event-stream"},
            )
        body = GEMINI if "generateContent" in path else CLAUDE if "messages" in path else CHAT
        return httpx.Response(200, json=body)

    transport = httpx.MockTransport(respond)
    return httpx.Client(transport=transport), httpx.AsyncClient(transport=transport), hits


def _bundle() -> dict:
    entry = {"model": "m", "input": None, "output": {"role": "assistant", "content": "recorded"}}
    return {"version": 2, "llm": [entry]}


def _own_spans(exporter: InMemorySpanExporter) -> int:
    """The drop-in's spans: another test module may have left a provider instrumentor active."""
    spans = exporter.get_finished_spans()
    return sum(s.instrumentation_scope.name == "tracely-sdk" for s in spans)


async def _run(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("provider", PROVIDERS)
async def test_client_wrapped_before_the_first_fixtures_block(
    provider: str, is_async: bool, http: tuple, exporter: InMemorySpanExporter
) -> None:
    sync, aio, hits = http
    call, text = PROVIDERS[provider](sync, aio, is_async)

    with tracely.fixtures(_bundle()) as report:
        assert text(await _run(call())) == "recorded"
        with pytest.raises(tracely.ReplayError):  # the one recording is used up
            await _run(call())
    assert hits == []
    assert report.served == ["llm:m"] and report.unused == []
    assert _own_spans(exporter) == 1

    exporter.clear()
    assert text(await _run(call())) == "live"
    assert len(hits) == 1
    assert _own_spans(exporter) == 1


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("provider", ["openai", "anthropic"])
async def test_prewrapped_streaming_call_is_refused_in_strict_replay(
    provider: str, is_async: bool, http: tuple
) -> None:
    sync, aio, hits = http
    call, _ = PROVIDERS[provider](sync, aio, is_async)
    with tracely.fixtures(_bundle()), pytest.raises(tracely.ReplayError):
        await _run(call(stream=True))
    assert hits == []


@pytest.mark.parametrize("wrap_first", [True, False], ids=["wrapped-before", "wrapped-after"])
@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
async def test_wrap_order_does_not_change_replay(
    is_async: bool, wrap_first: bool, http: tuple, exporter: InMemorySpanExporter
) -> None:
    """One span per call and one report line per call, served or lenient-live, either way round."""
    sync, aio, hits = http
    if not wrap_first:
        with tracely.fixtures({}):
            pass
    call, text = _openai(sync, aio, is_async)
    with tracely.fixtures(_bundle(), strict=False) as report:
        assert text(await _run(call())) == "recorded"
        assert _own_spans(exporter) == 1
        assert text(await _run(call())) == "live"
    assert _own_spans(exporter) == 2
    assert report.served == ["llm:m"] and report.live == ["llm:m"]
    assert len(hits) == 1


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
async def test_instrumented_google_still_works_live_after_replay(
    is_async: bool, http: tuple, exporter: InMemorySpanExporter
) -> None:
    oi = pytest.importorskip("openinference.instrumentation.google_genai")
    sync, aio, hits = http
    instrumentor = oi.GoogleGenAIInstrumentor()
    instrumentor.instrument()
    try:
        client = _gemini_client(sync, aio)
        models = client.aio.models if is_async else client.models
        with tracely.fixtures(_bundle()):
            resp = await _run(models.generate_content(model="m", contents="hi"))
            assert resp.text == "recorded"
        assert hits == []

        exporter.clear()
        assert (await _run(models.generate_content(model="m", contents="hi"))).text == "live"
        assert len(exporter.get_finished_spans()) == 1

        stream = await _run(models.generate_content_stream(model="m", contents="hi"))
        chunks = [c async for c in stream] if is_async else list(stream)
        assert [c.text for c in chunks] == ["live"]
        assert len(hits) == 2
    finally:
        instrumentor.uninstrument()
