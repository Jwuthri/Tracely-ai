"""`required_tools` when the tool loop runs in user code, with no TOOL span: the result comes back
in the next model call's messages, and that is the proof the required tool ran."""

from __future__ import annotations

import json

from tracely.domain.evaluation.evaluators.structural import RequiredToolsEvaluator
from tracely.domain.evaluation.results import RunContext


def _generation(
    messages: list[dict] | None = None,
    *,
    output: dict | list[dict] | None = None,
) -> dict:
    span: dict = {"type": "GENERATION"}
    if messages is not None:
        span["input"] = json.dumps(messages)
    if output is not None:
        span["output"] = json.dumps(output)
    return span


def _results(*spans: dict, tools: list[str]) -> list[tuple[str, str]]:
    results = RequiredToolsEvaluator().run(RunContext("p", "t", "t", list(spans)), {"tools": tools})
    return [(r.verdict, r.comment) for r in results]


ASK = {"role": "user", "content": "where is order 7?"}


def test_openai_tool_message_counts_as_called():
    history = [
        ASK,
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "shipped"},
    ]
    assert _results(_generation([ASK]), _generation(history), tools=["lookup"]) == [("PASS", "")]


def test_anthropic_tool_result_block_counts_as_called():
    history = [
        ASK,
        {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "tu1", "name": "lookup", "input": {}}],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "ok"}],
        },
    ]
    assert _results(_generation([ASK]), _generation(history), tools=["lookup"]) == [("PASS", "")]


def test_gemini_function_response_counts_as_called():
    history = [
        {"role": "user", "content": [{"type": "text", "text": "where is order 7?"}]},
        {
            "role": "model",
            "content": [{"type": "function_call", "id": "fc1", "name": "lookup", "args": {}}],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "function_response",
                    "id": "fc1",
                    "name": "lookup",
                    "response": {"s": "ok"},
                }
            ],
        },
    ]
    assert _results(_generation(history), tools=["lookup"]) == [("PASS", "")]


def test_tool_span_still_counts_as_called():
    spans = [_generation([ASK]), {"type": "TOOL", "name": "lookup"}]
    assert _results(*spans, tools=["lookup"]) == [("PASS", "")]


def test_requested_but_unanswered_tool_is_still_missing():
    history = [
        ASK,
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": "{}"},
                }
            ],
        },
    ]
    assert _results(_generation([ASK]), _generation(history), tools=["lookup"]) == [
        ("FAIL", "missing required tools: lookup")
    ]


def test_only_the_unexecuted_required_tool_is_reported():
    history = [
        ASK,
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "lookup", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "shipped"},
    ]
    assert _results(_generation(history), tools=["lookup", "refund"]) == [
        ("FAIL", "missing required tools: refund")
    ]
