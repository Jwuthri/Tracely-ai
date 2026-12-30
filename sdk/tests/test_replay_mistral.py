"""Hermetic replay must intercept the installed Mistral 2.x client."""

from __future__ import annotations

import inspect
import sys
import types

import pytest

import tracely_sdk as tracely


@pytest.fixture
def mistral_client(monkeypatch: pytest.MonkeyPatch):
    mistral = pytest.importorskip("tracely_sdk.mistral")
    tracely.init(env="prod", instrument=False)
    client = mistral._Mistral(api_key="fake-no-network")
    chat_cls = type(client.chat)
    live_calls: list[str] = []

    def complete(self, **kwargs):
        live_calls.append("sync")
        return {"live": True}

    async def complete_async(self, **kwargs):
        live_calls.append("async")
        return {"live": True}

    # Replace the transport entry points, and restore the class after the test.
    monkeypatch.setattr(chat_cls, "complete", complete)
    monkeypatch.setattr(chat_cls, "complete_async", complete_async)
    try:
        yield client, live_calls
    finally:
        client.__exit__(None, None, None)


def _bundle() -> dict:
    return {
        "version": 2,
        "llm": [
            {
                "model": "mistral-large",
                "input": [{"role": "user", "content": "hi"}],
                "output": {"role": "assistant", "content": "recorded reply"},
                "error": None,
            }
        ],
    }


@pytest.mark.parametrize("async_call", [False, True], ids=["sync", "async"])
async def test_real_mistral_client_replays_recording(mistral_client, async_call: bool) -> None:
    client, live_calls = mistral_client
    kwargs = {"model": "mistral-large", "messages": [{"role": "user", "content": "hi"}]}
    with tracely.fixtures(_bundle()) as report:
        if async_call:
            resp = await client.chat.complete_async(**kwargs)
        else:
            resp = client.chat.complete(**kwargs)

    assert live_calls == []
    assert resp.choices[0].message.content == "recorded reply"
    assert report.providers["mistral"] == "patched"
    assert not report.unused

    if async_call:
        outside = await client.chat.complete_async(**kwargs)
    else:
        outside = client.chat.complete(**kwargs)
    assert outside == {"live": True}


@pytest.mark.parametrize("async_call", [False, True], ids=["sync", "async"])
async def test_real_mistral_client_blocks_unrecorded_call(mistral_client, async_call: bool) -> None:
    client, live_calls = mistral_client
    kwargs = {"model": "mistral-large", "messages": [{"role": "user", "content": "hi"}]}
    with tracely.fixtures({}):
        with pytest.raises(tracely.ReplayError):
            if async_call:
                await client.chat.complete_async(**kwargs)
            else:
                client.chat.complete(**kwargs)
    assert live_calls == []


def test_legacy_mistral_replay_is_still_supported(monkeypatch: pytest.MonkeyPatch) -> None:
    class Chat:
        def complete(self, **kwargs):
            return {"live": True}

        async def complete_async(self, **kwargs):
            return {"live": True}

    legacy = types.ModuleType("mistralai.chat")
    legacy.Chat = Chat  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mistralai.client.chat", None)
    monkeypatch.setitem(sys.modules, "mistralai.chat", legacy)

    tracely._patch_mistral_replay()

    assert getattr(Chat.complete, "_tracely_replay", False)
    assert getattr(Chat.complete_async, "_tracely_replay", False)
    assert inspect.iscoroutinefunction(Chat.complete_async)
