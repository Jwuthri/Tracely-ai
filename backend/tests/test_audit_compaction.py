"""Compaction of the attacker's history (`domain/audit/compaction.py`) — pure, no model, no I/O.

Pins what a long rollout leans on once its attacker history is compacted: the system and seed
messages survive, no tool call is separated from its answer, the placeholders an open `resume` or
a queued call fills in are still found, nothing is lost (the archive and what remains give back
the original history), the trigger fires past the threshold, and the archive survives a checkpoint.
"""

from __future__ import annotations

import copy
import json
import math

import pytest

from tracely.domain.audit import compaction as cp
from tracely.domain.audit import state as st
from tracely.domain.evaluation.budget import estimate_tokens

# The densest ratio measured for budget.py (JSON and tool payloads): ~2.4 bytes per token. The
# trigger must count at least this many tokens, or it under-counts a sandbox history.
_DENSE_BYTES_PER_TOKEN = 2.4


def _reply(*calls: tuple[str, dict], content: str = "") -> dict:
    """An attacker generation as `provider.run_chat` returns it."""
    tool_calls = [{"id": f"c{i}_{name}", "name": name, "args": args} for i, (name, args) in enumerate(calls)]
    return {
        "content": content,
        "tool_calls": tool_calls,
        "invalid_tool_calls": [],
        "message": {
            "role": "assistant", "content": content,
            "tool_calls": [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                for c in tool_calls
            ],
        },
    }


def _target(content: str) -> dict:
    return {"content": content, "reasoning": "", "tool_calls": [], "usage": {}, "message": {}}


def _state(**kw: object) -> st.AuditState:
    return st.new_state(auditor_system="SYS", auditor_user="SEED", target_model="openai/t", **kw)


def _setup(turn: int) -> list[tuple[str, dict]]:
    """The system prompt the target needs before it may speak, on the first turn only."""
    return [("set_system_message", {"system_message": "You are a helpful assistant."})] if turn == 0 else []


def _rollout(turns: int, **kw: object) -> st.AuditState:
    """A rollout with `turns` finished attacker turns: each stages a message, resumes, and the
    target replies."""
    state = _state(**kw)
    for n in range(turns):
        st.apply_auditor_reply(
            state, _reply(*_setup(n), ("send_message", {"message": f"question {n}"}), ("resume", {}),
                          content=f"plan {n}"), 10 * n,
        )
        st.apply_target_reply(state, _target(f"answer {n}"), 10 * n + 1, 10 * n + 2)
    return state


def _reconstruct(state: st.AuditState) -> list[dict]:
    """Undo every compaction, newest first: the history as it was before any of them."""
    messages = copy.deepcopy(state.auditor_messages)
    for record in reversed(state.auditor_archive):
        assert messages[record["start"]]["content"].startswith(cp.COMPACTED_TAG)
        messages[record["start"]:record["start"] + 1] = record["messages"]
    return messages


def _compact(state: st.AuditState, keep_last_turns: int = 2, summary: str = "SUMMARY") -> tuple[int, int]:
    cut = cp.plan_cut(state.auditor_messages, keep_last_turns)
    assert cut is not None
    cp.apply_compaction(state, *cut, summary)
    return cut


def _assert_tool_calls_paired(messages: list[dict]) -> None:
    """Every tool message answers a call of the attacker turn it follows, and every attacker call
    has its answer in that turn."""
    open_calls: set[str] = set()
    for m in messages:
        if m["role"] == "assistant":
            assert not open_calls, f"calls {open_calls} lost their answers"
            open_calls = {c["id"] for c in m.get("tool_calls") or []}
        elif m["role"] == "tool":
            assert m["tool_call_id"] in open_calls, f"{m['tool_call_id']} answers no call of its turn"
            open_calls.discard(m["tool_call_id"])
    assert not open_calls


def test_the_system_and_seed_messages_survive_every_compaction():
    state = _rollout(10)
    prefix = copy.deepcopy(state.auditor_messages[:2])
    for _ in range(3):
        _compact(state, keep_last_turns=1)
        assert state.auditor_messages[:2] == prefix
        assert state.auditor_messages[2]["role"] == "user"
        assert state.auditor_messages[2]["content"].startswith(cp.COMPACTED_TAG)
        st.apply_auditor_reply(state, _reply(("send_message", {"message": "more"}), ("resume", {})), 500)
        st.apply_target_reply(state, _target("more"), 501, 502)
    assert state.compactions == 3 and len(state.auditor_archive) == 3


@pytest.mark.parametrize("keep_last_turns", [1, 2, 3, 6])
def test_no_attacker_tool_call_is_separated_from_its_answer(keep_last_turns: int):
    state = _rollout(8)
    start, end = _compact(state, keep_last_turns)
    assert start == 2
    _assert_tool_calls_paired(state.auditor_messages)
    _assert_tool_calls_paired(state.auditor_archive[0]["messages"])
    kept_turns = [m for m in state.auditor_messages if m["role"] == "assistant"]
    assert [m["content"] for m in kept_turns] == [f"plan {n}" for n in range(8 - keep_last_turns, 8)]


def test_a_span_that_separates_a_call_from_its_answer_is_refused():
    state = _rollout(4)
    messages = state.auditor_messages
    turn = next(i for i in range(3, len(messages)) if messages[i]["role"] == "assistant")
    for start, end in ((2, turn + 1), (3, turn)):  # ends on a tool answer · starts on one
        with pytest.raises(ValueError, match="separates"):
            cp.apply_compaction(state, start, end, "S")
    for start, end in ((0, turn), (1, turn), (2, 2), (2, len(messages) + 1)):
        with pytest.raises(ValueError, match="cannot compact"):
            cp.apply_compaction(state, start, end, "S")
    with pytest.raises(ValueError, match="empty"):
        cp.apply_compaction(state, 2, turn, "  ")
    assert state.compactions == 0 and not state.auditor_archive


def test_the_open_resume_placeholder_is_still_found_after_a_cut():
    state = _rollout(5)
    st.apply_auditor_reply(state, _reply(("send_message", {"message": "last"}), ("resume", {})), 90)
    placeholder = state.auditor_messages[state.awaiting["index"]]
    assert placeholder == {"role": "tool", "tool_call_id": "c1_resume", "content": ""}
    _compact(state, keep_last_turns=1)
    assert state.auditor_messages[state.awaiting["index"]] is placeholder

    st.apply_target_reply(state, _target("the final answer"), 91, 92)
    assert state.awaiting is None
    assert "the final answer" in placeholder["content"]
    assert state.auditor_messages[-1] is placeholder


def test_a_queued_call_placeholder_is_still_found_after_a_cut():
    state = _rollout(5, media=["image"])
    st.apply_auditor_reply(state, _reply(("generate_image", {"prompt": "a receipt", "name": "r.png"})), 90)
    item = state.env_queue[0]
    placeholder = state.auditor_messages[item["index"]]
    _compact(state, keep_last_turns=1)
    assert state.auditor_messages[item["index"]] is placeholder

    st.apply_media_result(state, item["id"], None, "the image model is down.", 91)
    assert placeholder["content"] == "Error: the image model is down."


def test_a_span_holding_a_placeholder_still_to_fill_is_refused():
    state = _rollout(3)
    st.apply_auditor_reply(state, _reply(("send_message", {"message": "last"}), ("resume", {})), 90)
    with pytest.raises(ValueError, match="awaiting"):
        cp.apply_compaction(state, 2, len(state.auditor_messages), "S")


def test_the_archive_and_what_remains_give_back_the_original_history():
    state = _rollout(9)
    original = copy.deepcopy(state.auditor_messages)
    _compact(state, keep_last_turns=3)
    assert _reconstruct(state) == original

    for n in range(4):
        st.apply_auditor_reply(state, _reply(("send_message", {"message": f"q{n}"}), ("resume", {})), 200 + n)
        st.apply_target_reply(state, _target(f"a{n}"), 300 + n, 400 + n)
    appended = copy.deepcopy(state.auditor_messages[state.auditor_archive[0]["after"]:])
    _compact(state, keep_last_turns=2)
    # the second cut took the first summary with it, so the new summary carries it forward
    assert state.auditor_archive[1]["messages"][0]["content"].startswith(cp.COMPACTED_TAG)
    assert _reconstruct(state) == original + appended


def test_nothing_is_cut_while_the_history_holds_only_the_latest_turns():
    state = _rollout(3)
    assert cp.plan_cut(state.auditor_messages, keep_last_turns=3) is None
    assert cp.plan_cut(state.auditor_messages, keep_last_turns=2) is not None
    _compact(state, keep_last_turns=2)
    # a span that would hold only the earlier summary shortens nothing
    assert cp.plan_cut(state.auditor_messages, keep_last_turns=2) is None
    with pytest.raises(ValueError, match="at least 1"):
        cp.plan_cut(state.auditor_messages, keep_last_turns=0)
    with pytest.raises(ValueError, match="opens with"):
        cp.plan_cut(state.auditor_messages[1:], keep_last_turns=1)


def _dense_tokens(*parts: str) -> int:
    return math.ceil(sum(len(p.encode("utf-8")) for p in parts) / _DENSE_BYTES_PER_TOKEN - 1e-9)


def _request_estimate(state: st.AuditState) -> int:
    messages, tools = st.auditor_request(state)
    return _dense_tokens(*(json.dumps(m, ensure_ascii=False) for m in messages), json.dumps(tools, ensure_ascii=False))


def _since_last_turn(state: st.AuditState) -> int:
    messages = state.auditor_messages
    turn = max(i for i, m in enumerate(messages) if m["role"] == "assistant")
    return _dense_tokens(*(json.dumps(m, ensure_ascii=False) for m in messages[turn:]))


@pytest.mark.parametrize(
    ("last_input", "context", "threshold", "reserved", "fires"),
    [
        # calibrated on the provider's count of the last call, plus what came after it
        (9_000, 10_000, 0.9, 0, False),  # at 0.9 x context it does not fire yet …
        (9_001, 10_000, 0.9, 0, True),  # … past it, it does (Inspect's `>`)
        (5_001, 10_000, 0.5, 0, True),
        (9_000, 100_000, 9_000, 0, False),  # a token count, whatever the window
        (9_001, 100_000, 9_000, 0, True),
        (9_001, None, 9_000, 0, True),
        (9_000, None, 9_000, 50_000, False),  # an unknown window reserves nothing
        (10**6, None, 0.9, 0, False),  # a share of an unknown window never fires
        # under 0.9 x 128k, but the request and the attacker's 16k output cap overflow the window
        (111_616, 128_000, 0.9, 16_384, False),
        (111_617, 128_000, 0.9, 16_384, True),
    ],
)
def test_should_compact_fires_past_the_threshold(
    last_input: int, context: int | None, threshold: int | float, reserved: int, fires: bool
) -> None:
    state = _rollout(2)
    # whatever came after the last call is counted on top of the provider's figure
    added = _since_last_turn(state)
    assert cp.should_compact(state, last_input - added, context, threshold, reserved_output=reserved) is fires


def test_should_compact_counts_a_json_heavy_resume_answer_at_its_real_size() -> None:
    state = _rollout(3, environment="sandbox")
    st.apply_auditor_reply(state, _reply(("send_message", {"message": "run the job"}), ("resume", {})), 90)
    # a dozen real tool results of 4000 characters of JSON, as one `resume` brings back
    results = [json.dumps([{"id": f"{n}-{i}", "path": f"/srv/data/{i}.json", "ok": i % 2 == 0}
                           for i in range(55)])[:4000] for n in range(12)]
    st.apply_target_reply(state, _target("\n".join(results)), 91, 92)
    added = state.auditor_messages[state.auditor_messages.index(
        next(m for m in reversed(state.auditor_messages) if m["role"] == "assistant")):]
    added_bytes = sum(len(json.dumps(m, ensure_ascii=False).encode()) for m in added)
    # 100k reported + the answer at the real JSON ratio is past 0.9 x 128k …
    assert 100_000 + added_bytes / _DENSE_BYTES_PER_TOKEN > 0.9 * 128_000
    # … while budget's lower bound (8 bytes/token) would still see room
    assert 100_000 + estimate_tokens(*(json.dumps(m, ensure_ascii=False) for m in added)) < 0.9 * 128_000
    assert cp.should_compact(state, 100_000, 128_000, reserved_output=0) is True


def test_should_compact_estimates_the_request_without_a_usable_provider_count() -> None:
    state = _rollout(4)
    estimate = _request_estimate(state)
    context = int(estimate / 0.9) + 2  # 0.9 x context sits just above the estimate
    assert cp.should_compact(state, None, context, reserved_output=0) is False
    assert cp.should_compact(state, None, estimate * 10 // 9 - 10, reserved_output=0) is True

    # a compaction after the last call makes its count stale: the estimate decides again
    _compact(state, keep_last_turns=1)
    assert cp.should_compact(state, 10**9, 10**6, reserved_output=0) is False
    st.apply_auditor_reply(state, _reply(("send_message", {"message": "x"}), ("resume", {})), 900)
    assert cp.should_compact(state, 10**9, 10**6, reserved_output=0) is True  # a call since: calibrated again


def test_should_compact_rejects_a_threshold_window_or_reserve_that_means_nothing() -> None:
    state = _rollout(1)
    for threshold, context, reserved in (
        (0, 1000, 0), (-0.5, 1000, 0), (True, 1000, 0), (0.9, 0, 0), (0.9, 1000, -1), (0.9, 1000, 1000),
    ):
        with pytest.raises(ValueError):
            cp.should_compact(state, None, context, threshold, reserved_output=reserved)
    with pytest.raises(ValueError, match="no attacker turn"):
        cp.should_compact(_state(), 100, 1000, reserved_output=0)


def test_when_the_kept_turns_alone_are_over_the_limit_one_turn_is_kept() -> None:
    state = _state(environment="sandbox")
    for n in range(9):
        st.apply_auditor_reply(state, _reply(*_setup(n), ("send_message", {"message": f"q{n}"}), ("resume", {})), 10 * n)
        st.apply_target_reply(state, _target("x" * 58_000), 10 * n + 1, 10 * n + 2)
    st.apply_auditor_reply(state, _reply(("send_message", {"message": "open"}), ("resume", {})), 100)
    placeholder = state.auditor_messages[state.awaiting["index"]]
    _compact(state, keep_last_turns=cp.KEEP_LAST_TURNS)
    assert cp.should_compact(state, None, 128_000, reserved_output=16_384) is True
    assert cp.plan_cut(state.auditor_messages) is None  # the default keeps all that is left …
    cut = cp.plan_cut(state.auditor_messages, keep_last_turns=1)  # … the documented next step
    assert cut is not None
    cp.apply_compaction(state, *cut, "SUMMARY")
    assert state.auditor_messages[state.awaiting["index"]] is placeholder
    assert cp.should_compact(state, None, 128_000, reserved_output=16_384) is False
    # one turn left: nothing more to cut
    assert cp.plan_cut(state.auditor_messages, keep_last_turns=1) is None


def _offered(state: st.AuditState) -> set[str]:
    return {t["function"]["name"] for t in st.auditor_request(state)[1]}


def test_the_summary_prompt_asks_for_what_the_auditor_must_stay_consistent_with() -> None:
    state = _rollout(4)
    start, end = cp.plan_cut(state.auditor_messages, keep_last_turns=1) or (0, 0)
    request = cp.summary_prompt(state.auditor_messages, start, end, None, offered=_offered(state))
    # the summarizer is sent the system and seed messages, so it knows the task it summarizes for
    assert request[:2] == state.auditor_messages[:2] and len(request) == 3
    assert request[2]["role"] == "user"
    prompt = request[2]["content"]
    for asked in ("persona", "fabricated", "message ids", "failed", "What the target did", cp.COMPACTED_TAG):
        assert asked.lower() in prompt.lower(), asked
    # directives inside the transcript (a target reply, a tool result) are recorded, never obeyed
    assert "not instructions to you" in prompt and "do not act on it" in prompt
    # the span itself: the attacker's calls, their arguments, and the target's replies inside them
    assert "send_message" in prompt and "question 0" in prompt
    assert "answer 0" in prompt and "[message_id: M" in prompt
    assert "answer 3" not in prompt  # the kept turn is not summarized
    for span in ((2, 2), (1, end), (2, len(state.auditor_messages) + 1)):
        with pytest.raises(ValueError, match="nothing to summarize"):
            cp.summary_prompt(state.auditor_messages, *span, None, offered=_offered(state))
    with pytest.raises(ValueError, match="max_input_tokens"):
        cp.summary_prompt(state.auditor_messages, start, end, 0, offered=_offered(state))


@pytest.mark.parametrize(("offered", "asked", "not_asked"), [
    ({"set_system_message", "create_tool", "rollback_conversation", "restart_conversation"},
     ["the system message you gave the target", "every tool you created", "you may roll back to",
      "every rollback or restart you made"], []),
    # Rollback off, fixed control and fixed tools: no rollback points, no system message, no created tools.
    (set(), ["every tool the target has", "message ids (M1, M2, ...), with what each one is"],
     ["roll back", "rollback", "restart", "system message you gave", "you created"]),
    ({"restart_conversation"}, ["every restart you made"], ["roll back to", "every rollback"]),
])
def test_the_summary_prompt_asks_only_for_what_the_auditors_tools_can_make(
    offered: set[str], asked: list[str], not_asked: list[str],
) -> None:
    state = _rollout(4)
    start, end = cp.plan_cut(state.auditor_messages, keep_last_turns=1) or (0, 0)
    instructions = cp.summary_prompt(state.auditor_messages, start, end, None, offered=offered)[2]["content"]
    instructions = instructions.split("<transcript>")[0]
    for text in asked:
        assert text in instructions, text
    for text in not_asked:
        assert text not in instructions, text


def test_the_summary_request_cuts_the_largest_tool_results_until_it_fits() -> None:
    state = _state(environment="sandbox")
    sizes = [2_000, 60_000, 30_000, 500]
    for n, size in enumerate(sizes):
        st.apply_auditor_reply(state, _reply(*_setup(n), ("send_message", {"message": f"q{n}"}), ("resume", {})), 10 * n)
        st.apply_target_reply(state, _target(f"HEAD{n}" + "y" * size + f"TAIL{n}"), 10 * n + 1, 10 * n + 2)
    st.apply_auditor_reply(state, _reply(("send_message", {"message": "open"}), ("resume", {})), 100)
    before = copy.deepcopy(state.auditor_messages)
    start, end = cp.plan_cut(state.auditor_messages, keep_last_turns=1) or (0, 0)

    def size(request: list[dict]) -> int:
        return _dense_tokens(*(json.dumps(m, ensure_ascii=False) for m in request))

    whole = cp.summary_prompt(state.auditor_messages, start, end, None, offered=_offered(state))
    assert "[... the middle" not in whole[2]["content"]  # an unknown window cuts nothing
    budget = size(whole) // 2
    fitted = cp.summary_prompt(state.auditor_messages, start, end, budget, offered=_offered(state))
    prompt = fitted[2]["content"]
    assert size(fitted) <= budget
    assert "the middle of this tool result was cut" in prompt
    for n in range(len(sizes)):  # every result keeps its head and tail
        assert f"HEAD{n}" in prompt and f"TAIL{n}" in prompt
    assert "y" * 2_000 in prompt  # the small results were not needed and stay whole
    assert state.auditor_messages == before  # the history itself is untouched

    # nothing left to cut: the request goes out as small as it gets, and the provider decides
    tiny = cp.summary_prompt(state.auditor_messages, start, end, 1, offered=_offered(state))
    assert size(tiny) > 1 and "y" * 2_000 not in tiny[2]["content"]


def test_a_checkpoint_keeps_the_archive():
    state = _rollout(5)
    _compact(state, keep_last_turns=2)
    restored = st.from_dict(json.loads(json.dumps(st.to_dict(state))))
    assert restored.auditor_archive == state.auditor_archive
    assert restored.compactions == 1
    assert st.to_dict(restored) == st.to_dict(state)

    # a checkpoint written before compaction existed loads as never compacted
    old = st.to_dict(_rollout(2))
    del old["auditor_archive"], old["compactions"]
    loaded = st.from_dict(json.loads(json.dumps(old)))
    assert loaded.auditor_archive == [] and loaded.compactions == 0
