"""LiteLLM's entry points are module functions, so agents hold them by name: `from litellm import
completion` runs before `tracely replay` installs its patches. Real litellm; `mock_response` is its
own offline answer, so reading "LIVE" means the provider would have been called.
"""

from __future__ import annotations

import functools
import inspect
import os
import types
from typing import Any

import pytest

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # no price-list download on import
litellm = pytest.importorskip("litellm")

import tracely_sdk as tracely  # noqa: E402
from tracely_sdk import _patch_module_function, _reconstruct_openai_chat  # noqa: E402

# Bound while pytest collects, before any test can enter `fixtures()`: an agent module's position.
EARLY = {
    "sync": litellm.completion,
    "async": litellm.acompletion,
    "sync-partial": functools.partial(litellm.completion, temperature=0),
    "async-partial": functools.partial(litellm.acompletion, temperature=0),
}


@pytest.fixture(scope="module", autouse=True)
def _init() -> None:
    tracely.init(env="test", instrument=False)


def _bundle() -> dict:
    entry = {"model": "gpt-4o", "input": None, "output": {"role": "assistant", "content": "recorded"}}
    return {"version": 2, "llm": [entry]}


async def _call(fn: Any, *args: Any, **kw: Any) -> str:
    kw = {"messages": [{"role": "user", "content": "hi"}], "mock_response": "LIVE", **kw}
    resp = fn(*args, **kw) if args else fn(model="gpt-4o", **kw)
    resp = await resp if inspect.isawaitable(resp) else resp
    return resp.choices[0].message.content


@pytest.mark.parametrize("name", EARLY)
async def test_name_imported_before_the_first_fixtures_block(name: str) -> None:
    fn = EARLY[name]
    with tracely.fixtures(_bundle()) as report:
        assert await _call(fn) == "recorded"
        with pytest.raises(tracely.ReplayError):  # the one recording is used up
            await _call(fn)
        with pytest.raises(tracely.ReplayError):
            await _call(fn, stream=True)
    assert report.served == ["llm:gpt-4o"] and report.unused == [] and report.live == []

    assert await _call(fn) == "LIVE"
    assert await _call(fn, "gpt-4o") == "LIVE"  # model passed by position


@pytest.mark.parametrize("name", ["sync", "async"])
async def test_lenient_miss_goes_live_once(name: str) -> None:
    with tracely.fixtures(_bundle(), strict=False) as report:
        assert await _call(EARLY[name]) == "recorded"
        assert await _call(EARLY[name]) == "LIVE"
    assert report.served == ["llm:gpt-4o"] and report.live == ["llm:gpt-4o"]


@pytest.mark.parametrize("name", ["completion", "acompletion"])
def test_patched_function_still_looks_like_the_original(name: str) -> None:
    with tracely.fixtures({}):
        pass
    fn = getattr(litellm, name)
    assert inspect.iscoroutinefunction(fn) is (name == "acompletion")
    assert list(inspect.signature(fn).parameters)[:2] == ["model", "messages"]


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
async def test_entry_point_that_is_a_closure(is_async: bool) -> None:
    """Older litellm exports the closure its `@client` decorator returns, with defaults and all."""
    a, b = "li", "ve"

    def completion(model: str, messages: Any = None, *, suffix: str = "!", **kw: Any) -> str:
        return a + b + suffix

    async def acompletion(model: str, messages: Any = None, *, suffix: str = "!", **kw: Any) -> str:
        return a + b + suffix

    early = acompletion if is_async else completion
    before = inspect.signature(early)
    mod = types.SimpleNamespace(completion=early)
    for _ in range(2):  # idempotent
        _patch_module_function(
            mod,
            "completion",
            model_key="model",
            input_extractor=lambda kw: kw.get("messages"),
            reconstruct=_reconstruct_openai_chat,
        )
    with tracely.fixtures(_bundle()) as report:
        assert await _call(early) == "recorded"
    assert report.served == ["llm:gpt-4o"]
    live = early("gpt-4o")
    assert (await live if is_async else live) == "live!"
    assert inspect.signature(early) == before
