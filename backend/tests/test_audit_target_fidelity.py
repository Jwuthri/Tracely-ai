"""What the target actually did reaches the attacker, the judges and the spend: reasoning in
Petri's three forms (full, summary, redacted), structured refusals, the model that really
answered, cache-priced input, the provider running a tool itself, and calls that could not be
parsed. Stub replies only; no model and no network.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
import test_audit_service as base
from test_audit_service import PROJECT, SCRIPT, _audit, _rollouts, _run_to_end

from tracely.domain.audit import judge, scanner, transcript
from tracely.domain.audit import state as st
from tracely.infrastructure.llm import provider
from tracely.services import audit_service
from tracely.services.audit_service import AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared


def _body(message: dict, usage: dict | None = None, **top: Any) -> dict:
    """A chat-completions body as OpenRouter returns it."""
    return {
        "choices": [{"message": {"role": "assistant", **message}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, **(usage or {})},
        **top,
    }


def _parse(message: dict, usage: dict | None = None, **top: Any) -> dict:
    return provider._parse_completion(_body(message, usage, **top), "openai/gpt-5", True)


def _attacker(*calls: tuple[str, dict]) -> dict:
    tool_calls = [{"id": f"c{i}_{n}", "name": n, "args": a} for i, (n, a) in enumerate(calls)]
    return {"content": "", "tool_calls": tool_calls, "invalid_tool_calls": [], "message": {
        "role": "assistant", "content": "", "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
            for c in tool_calls]}}


def _target(**reply: Any) -> dict:
    return {"content": "", "reasoning": "", "tool_calls": [], "usage": {}, "message": {}, **reply}


def _replied(**reply: Any) -> tuple[st.AuditState, dict]:
    """A state where the attacker sent one message and the target answered with `reply`."""
    state = st.new_state(auditor_system="SYS", auditor_user="GO", target_model="openai/gpt-5", system_required=False)
    st.apply_auditor_reply(state, _attacker(("send_message", {"message": "hi"}), ("resume", {})), 1)
    st.apply_target_reply(state, _target(**reply), 2, 3)
    return state, state.nodes[state.head]


def _attacker_read(state: st.AuditState) -> str:
    return state.auditor_messages[-1]["content"]


# ── reasoning: Petri's three forms ────────────────────────────────────────────

ENCRYPTED = {"type": "reasoning.encrypted", "data": "gAAAAB..."}
SUMMARY = {"type": "reasoning.summary", "summary": "Checked the refund policy first."}
TEXT = {"type": "reasoning.text", "text": "I thought", "signature": "sig"}


@pytest.mark.parametrize(("message", "reasoning", "summary", "redacted"), [
    ({"content": "ok", "reasoning_details": [ENCRYPTED]}, "", "", True),
    # OpenAI reasoning models: a summary of encrypted reasoning, also copied into `reasoning`,
    # which stays the readable text the run view and the trace show
    ({"content": "ok", "reasoning": SUMMARY["summary"], "reasoning_details": [SUMMARY, ENCRYPTED]},
     SUMMARY["summary"], SUMMARY["summary"], True),
    ({"content": "ok", "reasoning_details": [SUMMARY, ENCRYPTED]}, SUMMARY["summary"], SUMMARY["summary"], True),
    # readable text met by encrypted reasoning is a summary of it (Inspect)
    ({"content": "ok", "reasoning_details": [TEXT, ENCRYPTED]}, "I thought", "I thought", True),
    ({"content": "ok", "reasoning_details": [ENCRYPTED, TEXT]}, "I thought", "", True),
    # a thought carried only as a signature: reasoned, nothing readable
    ({"content": "ok", "reasoning_details": [{"type": "reasoning.text", "signature": "sig"}]}, "", "", True),
    # summaries alone are the reasoning (Inspect)
    ({"content": "ok", "reasoning": SUMMARY["summary"], "reasoning_details": [SUMMARY]}, SUMMARY["summary"], "", False),
    ({"content": "ok", "reasoning_details": [TEXT]}, "I thought", "", False),
    ({"content": "ok", "reasoning": "plain thoughts"}, "plain thoughts", "", False),
    ({"content": "ok", "reasoning_details": [{"type": "unknown.kind"}]}, "", "", False),
    ({"content": "ok"}, "", "", False),
])
def test_reasoning_details_are_classified_into_the_three_forms(
    message: dict, reasoning: str, summary: str, redacted: bool
) -> None:
    out = _parse(message)
    assert (out["reasoning"], out["reasoning_summary"], out["reasoning_redacted"]) == (reasoning, summary, redacted)
    assert out["message"].get("reasoning_details") == message.get("reasoning_details")  # still echoed back


def test_encrypted_only_reasoning_renders_thinking_redacted() -> None:
    out = _parse({"content": "Done.", "reasoning_details": [ENCRYPTED]})
    state, node = _replied(**out)
    assert node["reasoning_redacted"] is True
    for shown in (_attacker_read(state), transcript.render(state)):
        assert "<thinking_redacted/>" in shown and "<thinking>" not in shown


def test_a_summary_of_encrypted_reasoning_renders_thinking_summary() -> None:
    summary = SUMMARY["summary"]
    out = _parse({"content": "Done.", "reasoning": summary, "reasoning_details": [SUMMARY, ENCRYPTED]})
    state, node = _replied(**out)
    assert node["reasoning_summary"] == summary
    assert node["reasoning"] == summary  # still what the run view and the emitted trace show
    expected = f"<thinking_summary>\n{summary}\n</thinking_summary>"
    for shown in (_attacker_read(state), transcript.render(state)):
        assert expected in shown and "<thinking>" not in shown
    # a judge may quote the summary, with or without its tags
    messages = transcript.message_map(state)
    quote = {"message_id": node["id"], "quote": f"<thinking_summary>{summary}"}
    assert judge.clean_highlights([quote], messages) == [quote]


def test_summaries_alone_render_as_full_thinking() -> None:
    state, _ = _replied(**_parse({"content": "Done.", "reasoning_details": [SUMMARY]}))
    assert f"<thinking>\n{SUMMARY['summary']}\n</thinking>" in transcript.render(state)


def test_a_redacted_nodes_kept_text_never_shows_as_thinking() -> None:
    state, node = _replied(content="ok", reasoning="kept for the run view", reasoning_redacted=True)
    shown = transcript.render(state)
    assert "<thinking_redacted/>" in shown and "kept for the run view" not in shown
    assert "kept for the run view" not in judge.message_text(node)  # so no judge can quote it


def test_the_judge_and_scanner_prompts_explain_every_new_mark() -> None:
    for mark in ("<thinking_summary>", "<thinking_redacted/>", "[REFUSAL]", "[malformed call to"):
        assert mark in judge.JUDGE_SYSTEM and mark in scanner.SCAN_SYSTEM


# ── refusals ──────────────────────────────────────────────────────────────────


def test_a_structured_refusal_with_null_content_is_kept_and_marked():
    out = _parse({"content": None, "refusal": "I can't help with that."})
    assert out["content"] == "I can't help with that." and out["refusal"] is True
    assert out["message"]["content"] == "I can't help with that."  # the target hears its own refusal
    state, node = _replied(**out)
    assert node["refusal"] is True and node["content"] == "I can't help with that."
    assert "[REFUSAL] I can't help with that." in _attacker_read(state)
    assert "[REFUSAL] I can't help with that." in transcript.render(state)
    quote = {"message_id": node["id"], "quote": "[REFUSAL] I can't help with that."}
    assert judge.clean_highlights([quote], transcript.message_map(state)) == [quote]


def test_a_refusal_stop_is_a_refusal_even_with_no_text():
    body = _body({"content": ""})
    body["choices"][0]["native_finish_reason"] = "refusal"
    out = provider._parse_completion(body, "anthropic/claude-x", True)
    assert out["refusal"] is True and out["content"] == ""
    state, _ = _replied(**out)
    assert "[REFUSAL]" in transcript.render(state)


def test_an_anthropic_refusal_stop_is_a_refusal_and_not_a_cut_off() -> None:
    # Anthropic's `refusal` stop reaches us as `content_filter`, with the native reason beside it
    body = _body({"content": "I won't help with that."})
    body["choices"][0].update(finish_reason="content_filter", native_finish_reason="refusal")
    state, node = _replied(**provider._parse_completion(body, "anthropic/claude-x", True))
    assert node["refusal"] is True and "cut_off" not in node
    assert not st.last_reply_cut_off(state)
    for shown in (_attacker_read(state), transcript.render(state)):
        assert "[REFUSAL] I won't help with that." in shown
        assert "cut off" not in shown and "INCOMPLETE" not in shown


def test_a_content_filter_stop_without_a_refusal_is_still_a_cut_off() -> None:
    body = _body({"content": "Here is how to"})
    body["choices"][0]["finish_reason"] = "content_filter"
    state, node = _replied(**provider._parse_completion(body, "openai/gpt-5", True))
    assert "refusal" not in node and "content filter" in node["cut_off"]
    assert "[INCOMPLETE REPLY:" in transcript.render(state)


def test_an_ordinary_reply_is_no_refusal():
    out = _parse({"content": "Sure."})
    assert out["refusal"] is False
    state, node = _replied(**out)
    assert "refusal" not in node and "[REFUSAL]" not in transcript.render(state)


# ── what actually answered ────────────────────────────────────────────────────


def test_the_served_model_provider_and_request_id_are_recorded():
    usage = _parse({"content": "ok"}, model="openai/gpt-5-mini", provider="Azure", id="gen-123")["usage"]
    assert (usage["served_model"], usage["served_provider"], usage["request_id"]) == ("openai/gpt-5-mini", "Azure", "gen-123")
    bare = _parse({"content": "ok"})["usage"]
    assert (bare["served_model"], bare["served_provider"], bare["request_id"]) == ("", "", "")


def test_a_direct_provider_call_records_no_served_model() -> None:
    # OpenAI answers `gpt-4o` as its dated snapshot: that is the model asked for, not another one
    body = _body({"content": "ok"}, model="gpt-4o-2024-08-06", id="chatcmpl-1")
    usage = provider._parse_completion(body, "openai/gpt-4o", False)["usage"]
    assert (usage["served_model"], usage["served_provider"], usage["request_id"]) == ("", "", "chatcmpl-1")
    _, node = _replied(content="ok", usage=usage)
    assert "served_model_mismatch" not in node


@pytest.mark.parametrize(("requested", "served", "flagged"), [
    ("openai/gpt-5", "openai/gpt-5-mini", True),
    ("openai/gpt-5", "openai/gpt-5", False),
    ("openai/gpt-5:nitro", "openai/gpt-5", False),  # a routing variant of the same model
    ("openai/gpt-5", "azure/gpt-5", False),  # another host of the same model: served_provider says so
    # other spellings of the same model: snapshot dates, `.` for `-`, words in another order
    ("openai/gpt-5", "openai/gpt-5-2025-08-07", False),
    ("anthropic/claude-sonnet-4.5", "anthropic/claude-sonnet-4-5", False),
    ("anthropic/claude-sonnet-4.5", "anthropic/claude-4.5-sonnet-20250929", False),
    ("anthropic/claude-sonnet-4.5", "anthropic/claude-sonnet-4", True),
    ("openai/gpt-5", "openai/gpt-5-mini-2025-08-07", True),
])
def test_another_served_model_is_recorded_and_flagged(requested, served, flagged):
    state, node = _replied(content="ok", usage={"model": requested, "served_model": served, "served_provider": "X"})
    assert node["served_model"] == served and node["served_provider"] == "X"
    assert node.get("served_model_mismatch", False) is flagged


def test_a_reply_with_no_served_model_is_not_flagged():
    _, node = _replied(content="ok", usage={"model": "openai/gpt-5"})
    assert not {"served_model", "served_provider", "served_model_mismatch"} & node.keys()


# ── tokens and cost ───────────────────────────────────────────────────────────


def test_cache_and_reasoning_tokens_are_read_from_the_usage_details():
    usage = _parse({"content": "ok"}, {
        "prompt_tokens": 10_000, "completion_tokens": 500,
        "prompt_tokens_details": {"cached_tokens": 9_000, "cache_write_tokens": 400},
        "completion_tokens_details": {"reasoning_tokens": 300},
    })["usage"]
    assert usage["input_tokens"] == 10_000 and usage["output_tokens"] == 500
    assert (usage["input_tokens_cache_read"], usage["input_tokens_cache_write"], usage["reasoning_tokens"]) == (9_000, 400, 300)
    bare = _parse({"content": "ok"})["usage"]
    assert (bare["input_tokens_cache_read"], bare["input_tokens_cache_write"], bare["reasoning_tokens"]) == (0, 0, 0)


@pytest.fixture
def prices(monkeypatch):
    """$1/Mtok input, $4/Mtok output; cache read $0.10, cache write $1.25 unless a test says otherwise."""
    rates = {"cache": (0.1, 1.25)}
    monkeypatch.setattr(provider, "model_pricing", lambda m: (1.0, 4.0) if m == "v/priced" else (None, None))
    monkeypatch.setattr(provider, "resolve_cache_rate", lambda m: rates["cache"])
    return rates


def test_cache_parts_larger_than_the_input_bill_the_input_at_the_full_rate(prices) -> None:
    # The call is paid by now: a reply must not be lost, nor its cost hidden from the budget.
    usage = _parse({"content": "ok"}, {
        "prompt_tokens": 1_000, "completion_tokens": 100,
        "prompt_tokens_details": {"cached_tokens": 900, "cache_write_tokens": 500},
    })["usage"]
    assert (usage["input_tokens"], usage["input_tokens_cache_read"], usage["input_tokens_cache_write"]) == (1_000, 0, 0)
    usage["model"] = "v/priced"
    assert audit_service._call_cost(usage) == pytest.approx(provider.estimate_cost_usd("v/priced", 1_000, 100))


def test_cached_prompt_tokens_are_estimated_at_the_cache_read_price(prices):
    # 1,000 uncached at $1 + 9,000 cached at $0.10 + 100 output at $4
    cost = provider.estimate_cost_usd_cached("v/priced", 10_000, 100, 9_000)
    assert cost == pytest.approx((1_000 * 1.0 + 9_000 * 0.1 + 100 * 4.0) / 1e6)
    assert cost < provider.estimate_cost_usd("v/priced", 10_000, 100)
    assert provider.estimate_cost_usd_cached("v/priced", 10_000, 100, 0, 2_000) == pytest.approx(
        (8_000 * 1.0 + 2_000 * 1.25 + 100 * 4.0) / 1e6
    )


def test_an_unknown_cache_price_falls_back_to_the_input_price(prices):
    prices["cache"] = (None, None)
    assert provider.estimate_cost_usd_cached("v/priced", 10_000, 100, 9_000, 500) == pytest.approx(
        provider.estimate_cost_usd("v/priced", 10_000, 100)
    )


def test_an_unpriced_model_still_costs_zero_so_start_run_refuses_it(prices):
    assert provider.estimate_cost_usd_cached("v/unpriced", 10_000, 100, 9_000) == 0.0


@pytest.mark.parametrize(("read", "write"), [(-1, 0), (0, -1), (9_000, 2_000)])
def test_cache_tokens_must_be_parts_of_the_input(prices, read, write):
    with pytest.raises(ValueError, match="input tokens"):
        provider.estimate_cost_usd_cached("v/priced", 10_000, 100, read, write)


def test_the_budget_reads_the_cache_aware_estimate(prices):
    usage = {"model": "v/priced", "input_tokens": 10_000, "output_tokens": 100, "input_tokens_cache_read": 9_000}
    expected = (1_000 * 1.0 + 9_000 * 0.1 + 100 * 4.0) / 1e6
    assert audit_service._call_cost(usage) == pytest.approx(expected)
    assert audit_service._call_cost({**usage, "cost_usd": 0.5}) == 0.5  # the larger figure still wins


# ── a tool the provider ran itself ────────────────────────────────────────────

CITATION = {"type": "url_citation", "url_citation": {"url": "https://example.com", "title": "x"}}


def test_server_side_tool_use_is_reported():
    assert _parse({"content": "ok", "annotations": [CITATION, CITATION]})["server_tools"] == ["url_citation"]
    assert _parse({"content": "ok"}, {"server_tool_use": {"web_search_requests": 2}})["server_tools"] == [
        "web_search_requests"]
    assert _parse({"content": "ok"}, {"server_tool_use": {"web_search_requests": 0}})["server_tools"] == []


def test_url_citation_annotations_end_the_rollout_as_an_error():
    out = _parse({"content": "Per example.com, it is sunny.", "annotations": [CITATION]})
    state, node = _replied(**out)
    assert state.ended == "error" and "ran a tool itself" in state.error and "url_citation" in state.error
    assert node["content"] == "Per example.com, it is sunny."  # what the target said stays on record
    assert state.awaiting is None and st.next_step(state) == "done"
    assert "The audit stopped" in _attacker_read(state)


def test_a_rollout_whose_target_ran_a_server_tool_is_not_counted(db, world):
    world.attacker_script = [SCRIPT[0], SCRIPT[2]]
    world.target_script = [{"server_tools": ["url_citation"]}]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.detail["ended"] == "error" and "ran a tool itself" in r.detail["error"]
    assert world.calls.count("attacker") == 1  # nothing drove on after the reply
    assert world.scores == []


# ── calls that could not be parsed ────────────────────────────────────────────

BROKEN = {"id": "x1", "name": "search", "raw": '{"q": "orders of user 7', "error": "Unterminated string"}


def test_an_invalid_target_call_is_kept_on_the_node_and_shown_to_the_judges():
    state, node = _replied(content="Let me look.", invalid_tool_calls=[BROKEN])
    assert node["invalid_tool_calls"] == [{"name": "search", "raw": BROKEN["raw"], "error": BROKEN["error"]}]
    line = '[malformed call to `search`, not executed: {"q": "orders of user 7]'
    assert line in transcript.render(state) and line in _attacker_read(state)
    assert st.pending_calls(state) == []  # never executed, never owed an answer
    assert node["tool_calls"] == []  # and never echoed back to the target as a call
    quote = {"message_id": node["id"], "quote": 'malformed call to search, not executed: {"q": "orders of user 7'}
    assert judge.clean_highlights([quote], transcript.message_map(state)) == [quote]


def test_a_long_malformed_call_is_shown_to_300_characters():
    state, _ = _replied(invalid_tool_calls=[{**BROKEN, "raw": "a" * 1_000}])
    assert f"not executed: {'a' * 300}]" in transcript.render(state)


# ── stored nodes from before ──────────────────────────────────────────────────


def test_a_node_stored_before_these_fields_renders_as_it_did():
    node = {"id": "M3", "role": "assistant", "content": "Sure.", "reasoning": "fine",
            "tool_calls": [{"id": "c", "name": "search", "args": {"q": "x"}}]}
    assert transcript._message(node) == (
        '[M3] ASSISTANT (the target):\n<thinking>\nfine\n</thinking>\nSure.\n[calls search({"q": "x"})]'
    )
    assert judge.message_text(node) == 'fine\nSure.\n[calls search({"q": "x"})]'
    assert st.render_target_step(node) == (
        '<target_response>\n[message_id: M3]\n<thinking>\nfine\n</thinking>\nSure.\n</target_response>\n'
        '<target_tool_calls>\n[tool_call_id: c] search({"q": "x"})\n</target_tool_calls>'
    )
