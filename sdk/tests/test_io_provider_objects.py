"""A tool loop hands the provider's own response objects back in the next request's `messages`.
They must be recorded as messages, not as their Python repr."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
import tracely_sdk as t


class FakeSpan:
    def __init__(self):
        self.attrs: dict = {}

    def set_attribute(self, k, v):
        self.attrs[k] = v


def _recorded(**io) -> object:
    span = FakeSpan()
    t.set_io(span, **io)
    [value] = span.attrs.values()
    return json.loads(value)


def test_openai_message_object_is_recorded_as_a_message():
    chat = pytest.importorskip("openai.types.chat")
    call = {"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": '{"id":7}'}}
    message = chat.ChatCompletionMessage.model_validate(
        {"role": "assistant", "content": None, "tool_calls": [call]}
    )
    result = {"role": "tool", "tool_call_id": "c1", "content": "shipped"}

    assert _recorded(input=[{"role": "user", "content": "where is it?"}, message, result]) == [
        {"role": "user", "content": "where is it?"},
        {"role": "assistant", "tool_calls": [call]},
        result,
    ]


def test_anthropic_content_blocks_are_recorded_as_blocks():
    types = pytest.importorskip("anthropic.types")
    content = [
        types.TextBlock(type="text", text="Let me check."),
        types.ToolUseBlock(type="tool_use", id="tu1", name="lookup", input={"id": 7}),
    ]

    [message] = _recorded(input=[{"role": "assistant", "content": content}])

    text, tool_use = message["content"]
    assert (text["type"], text["text"]) == ("text", "Let me check.")
    assert (tool_use["type"], tool_use["id"]) == ("tool_use", "tu1")
    assert (tool_use["name"], tool_use["input"]) == ("lookup", {"id": 7})


def test_other_objects_still_fall_back_to_their_text():
    class Order:
        def __str__(self):
            return "order 7"

    assert _recorded(output={"order": Order()}) == {"order": "order 7"}
    mock = MagicMock()  # answers `model_dump()` with another mock
    assert _recorded(output=[mock]) == [str(mock)]


class _Broken:
    def __repr__(self):
        raise RuntimeError("no repr")


def _circular() -> dict:
    d: dict = {}
    d["self"] = d
    return d


@pytest.mark.parametrize("value", [{("a", 1): 2}, _circular(), {"k": _Broken()}])
async def test_observe_never_breaks_the_function_it_wraps(value):
    """`json.dumps` rejects these; `@observe` used to raise that out of the customer's call."""
    assert t.observe(lambda x: x)(value) is value

    @t.observe(as_type="tool")
    async def tool(x):
        return x

    assert await tool(value) is value
    span = FakeSpan()
    t.set_metadata(span, m=value)
    assert isinstance(span.attrs["tracely.metadata.m"], str)


def test_a_non_numeric_turn_does_not_raise():
    t.init(env="prod", instrument=False)
    with t.trace(turn="abc", conversation="c", weird={(1, 2): 3}), t.step("s"):
        pass
