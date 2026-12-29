"""`tool_consistency` when the tool loop runs in user code, with no TOOL span: the result comes back
in the next model call's messages, and that is the proof the tool ran."""

from __future__ import annotations

import json

from tracely.domain.evaluation.evaluators.structural import ToolConsistencyEvaluator
from tracely.domain.evaluation.results import RunContext


def _generation(
    messages: list[dict] | None = None,
    requested: tuple[str, ...] = (),
    *,
    output: dict | list[dict] | None = None,
) -> dict:
    span: dict = {"type": "GENERATION", "tool_call_names": list(requested)}
    if messages is not None:
        span["input"] = json.dumps(messages)
    if output is not None:
        span["output"] = json.dumps(output)
    return span


def _verdict(*spans: dict) -> tuple[str, str]:
    [result] = ToolConsistencyEvaluator().run(RunContext("p", "t", "t", list(spans)), {})
    return result.verdict, result.comment


ASK = {"role": "user", "content": "where is order 7, and what is the weather?"}


def _tool_use(call_id: str, name: str) -> dict:
    return {"type": "tool_use", "id": call_id, "name": name, "input": {}}


def _tool_result(call_id: str) -> dict:
    return {"type": "tool_result", "tool_use_id": call_id, "content": "ok"}


def test_anthropic_tool_result_blocks_count_as_executed():
    history = [
        ASK,
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "Checking."}, _tool_use("tu1", "lookup")],
        },
        {"role": "user", "content": [_tool_result("tu1")]},
    ]
    assert _verdict(_generation([ASK], ("lookup",)), _generation(history)) == ("PASS", "")


def test_anthropic_tool_without_a_result_still_fails():
    history = [
        ASK,
        {"role": "assistant", "content": [_tool_use("tu1", "lookup"), _tool_use("tu2", "weather")]},
        {"role": "user", "content": [_tool_result("tu1")]},
    ]
    assert _verdict(_generation([ASK], ("lookup", "weather")), _generation(history)) == (
        "FAIL",
        "requested but not executed: weather",
    )


def test_openai_tool_messages_count_as_executed():
    call = {"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": "{}"}}
    history = [
        ASK,
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
    ]
    assert _verdict(_generation([ASK], ("lookup",)), _generation(history)) == ("PASS", "")


def test_single_dict_openai_output_matches_tool_result_in_next_turn():
    call = {"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": "{}"}}
    first = _generation(
        [ASK],
        ("lookup",),
        output={"role": "assistant", "content": None, "tool_calls": [call]},
    )
    followup = _generation([{"role": "tool", "tool_call_id": "c1", "content": "ok"}])
    assert _verdict(first, followup) == ("PASS", "")


def test_single_dict_anthropic_output_matches_tool_result_in_next_turn():
    first = _generation(
        [ASK],
        ("lookup", "weather"),
        output={
            "role": "assistant",
            "content": [_tool_use("tu1", "lookup"), _tool_use("tu2", "weather")],
        },
    )
    followup = _generation([{"role": "user", "content": [_tool_result("tu1")]}])
    assert _verdict(first, followup) == ("FAIL", "requested but not executed: weather")

    followup_all = _generation(
        [{"role": "user", "content": [_tool_result("tu1"), _tool_result("tu2")]}]
    )
    assert _verdict(first, followup_all) == ("PASS", "")


def test_gemini_function_response_blocks_count_as_executed():
    first = _generation(
        [ASK],
        ("lookup", "weather"),
        output={
            "role": "model",
            "content": [
                {"type": "function_call", "id": "fc1", "name": "lookup", "args": {}},
                {"type": "function_call", "id": "fc2", "name": "weather", "args": {}},
            ],
        },
    )
    followup = _generation(
        [
            {
                "role": "user",
                "content": [
                    {"type": "function_response", "name": "lookup", "response": {"ok": True}},
                    {"type": "function_response", "id": "fc2", "response": {"temp": 20}},
                ],
            }
        ]
    )
    assert _verdict(first, followup) == ("PASS", "")
