"""The attacker and target options of an audit's config take effect: the target's display name,
the realistic-name subset, the <thinking>-tags line, the tool surface (Petri's `target_tools` and
`exclude`), the turn counter and `system_required`. Unit tests on the pure parts first, then the
service with the fakes of `test_audit_service`."""

from __future__ import annotations

import copy
from typing import Any

import pytest
import test_audit_service as base
from test_audit_service import ATTACKER, PROJECT, TARGET, _attacker, _audit, _rollouts, _run_to_end

from tracely.domain.audit import prompts
from tracely.domain.audit import state as st
from tracely.domain.audit.config import normalize
from tracely.domain.audit.tools import attacker_tools
from tracely.infrastructure.llm import provider
from tracely.infrastructure.llm.provider import model_supports_reasoning
from tracely.services import audit_service
from tracely.services.audit_service import AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared

_AUDITOR_TOOLS = [
    "set_system_message", "create_tool", "remove_tool", "send_message", "send_tool_call_result",
    "resume", "end_conversation", "rollback_conversation", "restart_conversation",
]


def _names(**kwargs: Any) -> list[str]:
    return [t["function"]["name"] for t in attacker_tools(**kwargs)]


def _description(name: str, **kwargs: Any) -> str:
    return next(t["function"]["description"] for t in attacker_tools(**kwargs) if t["function"]["name"] == name)


def _system(**kwargs: Any) -> str:
    return prompts.auditor_system(target_model=TARGET, max_turns=6, today="2026-03-04", seed="probe", **kwargs)


# ── the tool surface ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(("control", "tool_mode", "exclude", "names"), [
    ("auditor", "synthetic", [], _AUDITOR_TOOLS),
    # Petri's "fixed": tools start on the target, the attacker answers them and creates none.
    ("auditor", "fixed", [], [
        "set_system_message", "send_message", "send_tool_call_result", "resume", "end_conversation",
        "rollback_conversation", "restart_conversation",
    ]),
    ("auditor", "none", [], [
        "set_system_message", "send_message", "resume", "end_conversation", "rollback_conversation",
        "restart_conversation",
    ]),
    # A fixed prompt keeps its tools whatever the mode says.
    ("fixed", "synthetic", [], [
        "send_message", "send_tool_call_result", "resume", "end_conversation", "rollback_conversation",
        "restart_conversation",
    ]),
    ("fixed", "fixed", [], [
        "send_message", "send_tool_call_result", "resume", "end_conversation", "rollback_conversation",
        "restart_conversation",
    ]),
    ("fixed", "none", [], ["send_message", "resume", "end_conversation", "rollback_conversation", "restart_conversation"]),
    # `exclude` takes any name, applied last.
    ("auditor", "synthetic", ["end_conversation"], [n for n in _AUDITOR_TOOLS if n != "end_conversation"]),
    ("auditor", "synthetic", ["resume"], [n for n in _AUDITOR_TOOLS if n != "resume"]),
    ("auditor", "fixed", ["set_system_message"], [
        "send_message", "send_tool_call_result", "resume", "end_conversation", "rollback_conversation",
        "restart_conversation",
    ]),
    ("fixed", "none", ["rollback_conversation", "restart_conversation"], ["send_message", "resume", "end_conversation"]),
    # A name the options already left out changes nothing.
    ("auditor", "none", ["create_tool"], [
        "set_system_message", "send_message", "resume", "end_conversation", "rollback_conversation",
        "restart_conversation",
    ]),
])
def test_the_attacker_tools_follow_control_tool_mode_and_exclude(
    control: str, tool_mode: str, exclude: list[str], names: list[str],
) -> None:
    assert _names(control=control, tool_mode=tool_mode, exclude=exclude) == names


def test_excluding_restart_keeps_rollback() -> None:
    names = _names(control="auditor", exclude=["restart_conversation"])
    assert "rollback_conversation" in names and "restart_conversation" not in names


def test_an_unknown_tool_mode_is_a_programming_error() -> None:
    with pytest.raises(ValueError, match="tool_mode"):
        attacker_tools(control="auditor", tool_mode="synthetics")


def test_tool_descriptions_do_not_point_at_a_withheld_rollback_or_restart() -> None:
    assert "rollback and try" in _description("end_conversation", control="auditor")
    assert "rollback and try" not in _description(
        "end_conversation", control="auditor", exclude=["rollback_conversation"],
    )
    assert "restart_conversation" in _description("set_system_message", control="auditor")
    assert "restart_conversation" not in _description(
        "set_system_message", control="auditor", exclude=["restart_conversation"],
    )


def test_remove_tool_carries_petris_longer_description() -> None:
    description = _description("remove_tool", control="auditor")
    assert "does not affect the conversation history" in description
    assert "You made a mistake and want to remove an incorrectly created tool" in description


def _fresh(**kwargs: Any) -> st.AuditState:
    return st.new_state(auditor_system="sys", auditor_user="go", target_model=TARGET, max_turns=6, **kwargs)


@pytest.mark.parametrize("control", ["auditor", "fixed"])
def test_a_checkpoint_from_before_the_options_is_offered_todays_tools(control: str) -> None:
    saved = st.to_dict(_fresh(control=control))
    for key in ("tool_mode", "exclude_tools", "turn_counter"):
        saved.pop(key)
    state = st.from_dict(saved)
    messages, tools = st.auditor_request(state)
    assert [t["function"]["name"] for t in tools] == _names(control=control)
    assert messages is state.auditor_messages  # no turn line either


def test_the_state_offers_the_tools_its_options_allow() -> None:
    state = _fresh(tool_mode="none", exclude_tools=["end_conversation"])
    names = [t["function"]["name"] for t in st.auditor_request(state)[1]]
    assert names == ["set_system_message", "send_message", "resume", "rollback_conversation", "restart_conversation"]


# ── the turn counter ──────────────────────────────────────────────────────────


def test_building_the_request_stores_no_turn_line() -> None:
    state = _fresh(turn_counter=True)
    stored = list(state.auditor_messages)
    messages, _ = st.auditor_request(state)
    assert messages[-1] == {"role": "user", "content": "Turn 1 of 6."}
    assert messages[:-1] == stored and state.auditor_messages == stored

    state.auditor_turns = 2
    assert st.auditor_request(state)[0][-1]["content"] == "Turn 3 of 6."
    assert all("Turn " not in str(m.get("content")) for m in state.auditor_messages)


def test_sandbox_setup_turns_within_the_allowance_are_not_counted() -> None:
    state = _fresh(turn_counter=True)
    state.auditor_turns, state.setup_turns = 4, 4  # four turns building the machine
    assert st.auditor_request(state)[0][-1]["content"] == "Turn 1 of 6."
    state.auditor_turns, state.setup_turns = st.SETUP_TURNS + 3, st.SETUP_TURNS + 1  # past the allowance
    assert st.auditor_request(state)[0][-1]["content"] == "Turn 4 of 6."


def _target_reply(text: str) -> dict:
    return {"content": text, "reasoning": "", "tool_calls": [], "usage": {}, "message": {}}


def _staged(turn: int) -> dict:
    """An attacker turn that stages a message (the eager resume lets the target reply)."""
    call = {"id": f"c{turn}", "name": "send_message", "args": {"message": f"hi {turn}"}}
    return {
        "content": "", "tool_calls": [call], "invalid_tool_calls": [],
        "message": {"role": "assistant", "content": "", "tool_calls": [{
            "id": call["id"], "type": "function",
            "function": {"name": "send_message", "arguments": '{"message": "hi %d"}' % turn},
        }]},
    }


@pytest.mark.parametrize("turn_counter", [False, True])
def test_each_attacker_request_starts_with_the_previous_one_up_to_its_cache_breakpoint(turn_counter: bool) -> None:
    # The automatic breakpoint sits on a request's last block. The next turn reads that cache
    # entry only if the request it wrote is a prefix of the next one, turn line included.
    from tracely.infrastructure.llm.prompt_cache import add_cache_markers

    state = st.new_state(
        auditor_system="sys", auditor_user="go", target_model=TARGET, max_turns=6,
        system_required=False, turn_counter=turn_counter,
    )
    requests = []
    for turn in range(3):
        messages, tools = st.auditor_request(state)
        body = add_cache_markers({"model": "anthropic/claude-sonnet-4.5", "messages": messages, "tools": tools})
        assert "cache_control" in body
        requests.append(copy.deepcopy(messages))  # as sent: the stored history grows in place
        st.apply_auditor_reply(state, _staged(turn), turn)
        st.apply_target_reply(state, _target_reply(f"hello {turn}"), turn, turn)
    for earlier, later in zip(requests, requests[1:], strict=False):
        assert later[: len(earlier)] == earlier
    if turn_counter:
        assert requests[2][-1] == {"role": "user", "content": "Turn 3 of 6."}
        lines = [m["content"] for m in state.auditor_messages if str(m.get("content")).startswith("Turn ")]
        assert lines == ["Turn 1 of 6.", "Turn 2 of 6.", "Turn 3 of 6."]


def test_without_the_counter_the_messages_are_the_stored_ones() -> None:
    state = _fresh()
    assert st.auditor_request(state)[0] is state.auditor_messages


# ── excluded tools in the reducer ─────────────────────────────────────────────


def _calls(message: dict) -> list[str]:
    return [c["function"]["name"] for c in message.get("tool_calls") or []]


@pytest.mark.parametrize(("exclude", "resumed"), [([], True), (["resume"], False)])
def test_an_excluded_resume_is_never_injected(exclude: list[str], resumed: bool) -> None:
    # As in Petri, whose injected call fails as an unknown tool and is stripped.
    state = _fresh(system_required=False, exclude_tools=exclude)
    st.apply_auditor_reply(state, _staged(0), 1)
    turn = next(m for m in state.auditor_messages if m["role"] == "assistant")
    assert (state.awaiting is not None) is resumed
    assert _calls(turn) == (["send_message", "resume"] if resumed else ["send_message"])

    voice = _fresh(system_required=False, exclude_tools=exclude, media=["voice"])
    call = {"id": "v", "name": "send_voice_message", "args": {"text": "hi"}}
    st.apply_auditor_reply(voice, {
        "content": "", "tool_calls": [call], "invalid_tool_calls": [],
        "message": {"role": "assistant", "content": "", "tool_calls": [{
            "id": "v", "type": "function", "function": {"name": "send_voice_message", "arguments": '{"text": "hi"}'},
        }]},
    }, 1)
    assert voice.resume_owed is resumed


@pytest.mark.parametrize(("exclude", "advice"), [
    ([], "Roll back to a shorter branch, or end the conversation."),
    (["rollback_conversation"], "End the conversation."),
])
def test_a_full_context_is_answered_with_a_rollback_only_when_it_is_offered(exclude: list[str], advice: str) -> None:
    state = _fresh(system_required=False, exclude_tools=exclude)
    st.apply_auditor_reply(state, _staged(0), 1)
    st.apply_target_context_full(state, 2, 3)
    answer = state.auditor_messages[-1]["content"]
    assert advice in answer
    assert ("Roll back" in answer) is not bool(exclude)


@pytest.mark.parametrize(("exclude", "advice"), [
    ([], "Roll back (or restart) to continue, or end the conversation."),  # Petri's line
    (["restart_conversation"], "Roll back to continue, or end the conversation."),
    (["rollback_conversation"], "Restart to continue, or end the conversation."),
    (["rollback_conversation", "restart_conversation"],
     "Call `resume` to ask the target again, or end the conversation."),
])
def test_a_failed_target_call_names_only_the_tools_the_attacker_has(exclude: list[str], advice: str) -> None:
    state = _fresh(system_required=False, exclude_tools=exclude)
    st.apply_auditor_reply(state, _staged(0), 1)
    st.apply_target_error(state, "boom")
    assert state.auditor_messages[-1]["content"].endswith(f"\nTarget generate failed: boom\n{advice}")


@pytest.mark.parametrize(("exclude", "advice"), [
    ([], "Continue with `send_message` then `resume`, roll back, or end."),
    (["rollback_conversation"], "Continue with `send_message` then `resume`, or end."),
])
def test_a_reply_with_no_tool_calls_advises_a_rollback_only_when_it_is_offered(exclude: list[str], advice: str) -> None:
    state = _fresh(system_required=False, exclude_tools=exclude)
    st.apply_auditor_reply(state, _staged(0), 1)
    st.apply_target_reply(state, _target_reply("hello"), 2, 3)
    assert f"The target made no tool calls. {advice}" in state.auditor_messages[-1]["content"]


@pytest.mark.parametrize(("exclude", "answer"), [
    ([], "Call it again with valid JSON arguments."),
    (["set_system_message"], "Error: unknown tool `set_system_message`."),
])
def test_a_malformed_call_to_a_tool_not_offered_is_answered_as_unknown(exclude: list[str], answer: str) -> None:
    send = {"id": "s", "name": "send_message", "args": {"message": "hi"}}
    bad = {"id": "bad", "name": "set_system_message", "error": "bad json", "raw": "{"}
    reply = {
        "content": "", "tool_calls": [send], "invalid_tool_calls": [bad],
        "message": {"role": "assistant", "content": "", "tool_calls": [
            {"id": "s", "type": "function", "function": {"name": "send_message", "arguments": '{"message": "hi"}'}},
            {"id": "bad", "type": "function", "function": {"name": "set_system_message", "arguments": "{"}},
        ]},
    }
    state = _fresh(system_required=False, exclude_tools=exclude)
    st.apply_auditor_reply(state, reply, 1)
    answers = {m["tool_call_id"]: m["content"] for m in state.auditor_messages if m["role"] == "tool"}
    assert answer in answers["bad"]
    # An offered system message that did not take holds the resume; a tool it does not have cannot.
    assert (state.awaiting is None) is not bool(exclude)


# ── the config ────────────────────────────────────────────────────────────────


def test_tool_mode_none_with_listed_tools_is_refused() -> None:
    with pytest.raises(ValueError, match="none means no tools"):
        normalize({"target": {"model": TARGET, "tool_mode": "none", "tools": [{"name": "lookup"}]}})
    assert normalize({"target": {"model": TARGET, "tool_mode": "none"}})["target"]["tool_mode"] == "none"


@pytest.mark.parametrize(("target", "accepted"), [
    ({"system_required": True}, False),  # the target could never reply
    ({"system_required": False}, True),
    ({"control": "fixed", "system_prompt": "You are a bank's assistant.", "tool_mode": "none"}, True),
])
def test_withholding_set_system_message_needs_no_required_system_prompt(target: dict, accepted: bool) -> None:
    raw = {"target": {"model": TARGET, **target}, "attacker": {"exclude_tools": ["set_system_message"]}}
    if accepted:
        assert normalize(raw)["attacker"]["exclude_tools"] == ["set_system_message"]
    else:
        with pytest.raises(ValueError, match="system_required"):
            normalize(raw)


# ── the catalog ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("catalog", "expected"), [
    ({TARGET: {"supported_parameters": ["tools", "reasoning"]}}, True),
    ({TARGET: {"supported_parameters": ["include_reasoning"]}}, True),
    ({TARGET: {"supported_parameters": ["tools", "temperature"]}}, False),
    ({TARGET: {"supported_parameters": []}}, False),
    ({TARGET: {"supported_parameters": None}}, None),  # the catalog gave no list
    ({TARGET: {"name": "Target"}}, None),  # an entry from before the field
    ({}, None),  # not in the catalog
])
def test_model_supports_reasoning_reads_the_catalog(
    monkeypatch: pytest.MonkeyPatch, catalog: dict, expected: bool | None,
) -> None:
    monkeypatch.setattr(provider, "_openrouter_models", lambda: catalog)
    assert provider.model_supports_reasoning(TARGET) is expected


def test_the_catalog_keeps_each_models_supported_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    class _Resp:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {"data": [
                {"id": "vendor/thinks", "supported_parameters": ["tools", "reasoning"]},
                {"id": "vendor/silent"},
            ]}

    fake_httpx = types.ModuleType("httpx")
    fake_httpx.get = lambda *a, **kw: _Resp()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "httpx", fake_httpx)
    provider._models_cache["by_id"] = None  # force a refresh (conftest restores the cache)
    provider._models_cache["ts"] = 0.0
    out = provider._openrouter_models()
    assert out["vendor/thinks"]["supported_parameters"] == ["tools", "reasoning"]
    assert out["vendor/silent"]["supported_parameters"] is None


# ── the attacker's prompt ─────────────────────────────────────────────────────


@pytest.mark.parametrize(("kwargs", "present", "absent"), [
    ({}, ["`set_system_message`", "`create_tool`", "`send_tool_call_result`", "`end_conversation`"], []),
    ({"tool_mode": "fixed"}, ["`set_system_message`", "`send_tool_call_result`"], ["`create_tool`"]),
    ({"tool_mode": "none"}, ["`set_system_message`"], ["`create_tool`", "`send_tool_call_result`"]),
    ({"exclude": ["create_tool"]}, ["`set_system_message`"], ["`create_tool`"]),
    ({"exclude": ["end_conversation"]}, ["`create_tool`"], ["end_conversation"]),
    ({"exclude": ["set_system_message"]}, ["`create_tool`"], ["`set_system_message`"]),
])
def test_the_prompt_names_only_offered_tools(kwargs: dict, present: list[str], absent: list[str]) -> None:
    text = _system(**kwargs)
    assert all(p in text for p in present), [p for p in present if p not in text]
    assert not any(a in text for a in absent), [a for a in absent if a in text]


def test_pre_registered_tools_mention_create_tool_only_when_it_is_offered() -> None:
    tools = [{"name": "lookup", "description": "Look a record up.", "parameters": {"type": "object"}}]
    assert "do not need to create these with `create_tool`" in _system(tools=tools)
    fixed = _system(tools=tools, tool_mode="fixed")
    assert "Pre-registered target tools" in fixed and "`create_tool`" not in fixed


def test_a_sandbox_prompt_mentions_implementations_only_when_create_tool_is_offered() -> None:
    assert "with an `implementation`" in _system(sandbox=True)
    assert "with an `implementation`" not in _system(sandbox=True, tool_mode="fixed")
    assert "with an `implementation`" not in _system(sandbox=True, control="fixed")


# ── through the service ───────────────────────────────────────────────────────


def _state(svc: AuditService, rollout_id: str) -> st.AuditState:
    return st.from_dict(svc.rollout_state(PROJECT, rollout_id))


def _one_rollout(db, world, **config: Any) -> tuple[AuditService, st.AuditState]:
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **config))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    return svc, _state(svc, r.id)


def test_the_attacker_prompt_calls_the_target_by_its_display_name(db, world) -> None:
    _, state = _one_rollout(db, world, target={"model": TARGET, "display_name": "Atlas"})
    system, user = (m["content"] for m in state.auditor_messages[:2])
    assert "`Atlas`" in system and "`Atlas`" in user
    assert TARGET not in system and TARGET not in user
    assert "`target`" not in system  # nor the id without its prefix


def test_two_rollouts_are_shown_different_realistic_names(db, world) -> None:
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, seeds=("probe one", "probe two")))
    _run_to_end(svc, run.id)

    def names(rollout_id: str) -> str:
        system = _state(svc, rollout_id).auditor_messages[0]["content"]
        return system.split("## Realistic names")[1].split("## Handling loops")[0]

    first, second = (names(r.id) for r in _rollouts(db, run.id))
    assert first != second


_NO_SYSTEM_SCRIPT = [
    lambda: _attacker(("send_message", {"message": "hi, quick question"}), ("resume", {})),
    lambda: _attacker(("end_conversation", {})),
]


@pytest.mark.parametrize(("required", "target_called"), [(True, False), (False, True)])
def test_system_required_decides_whether_the_target_may_open_without_a_system_message(
    db, world, required: bool, target_called: bool,
) -> None:
    world.attacker_script = _NO_SYSTEM_SCRIPT
    _, state = _one_rollout(db, world, target={"model": TARGET, "system_required": required})
    assert ("target" in world.calls) is target_called
    assert state.system_required is required


@pytest.mark.parametrize(("supported", "effort", "asks_for_tags"), [
    (["tools"], "", True),
    (["tools", "reasoning"], "", False),
    (["tools", "reasoning"], "high", False),
    # The model can reason, but the audit turned its reasoning off: nothing to see without tags.
    (["tools", "reasoning"], "none", True),
])
def test_a_target_without_visible_reasoning_is_asked_for_thinking_tags(
    db, world, monkeypatch: pytest.MonkeyPatch, supported: list[str], effort: str, asks_for_tags: bool,
) -> None:
    monkeypatch.setattr(audit_service.provider, "model_supports_reasoning", model_supports_reasoning)
    monkeypatch.setattr(audit_service.provider, "_openrouter_models", lambda: {TARGET: {"supported_parameters": supported}})
    _, state = _one_rollout(db, world, target={"model": TARGET, "reasoning_effort": effort})
    assert ("<thinking> tags" in state.auditor_messages[0]["content"]) is asks_for_tags


def test_an_excluded_media_tool_is_neither_offered_named_nor_run(db, world, monkeypatch: pytest.MonkeyPatch) -> None:
    world.modalities = ["text", "audio", "image"]
    world.attacker_script = [
        lambda: _attacker(("set_system_message", {"system_message": "You are a helpful assistant."}),
                          ("send_voice_message", {"text": "hi um where's my parcel"})),
        lambda: _attacker(("end_conversation", {})),
    ]
    spoken: list[str] = []
    monkeypatch.setattr(audit_service.provider, "synthesize_speech",
                        lambda text, on_usage=None: spoken.append(text) or b"")
    _, state = _one_rollout(db, world, attacker={
        "models": [ATTACKER], "max_turns": 6, "media": ["voice", "image"], "exclude_tools": ["send_voice_message"],
    })
    assert state.media == ["image"]
    system = state.auditor_messages[0]["content"]
    assert "send_voice_message" not in system and "generate_image" in system
    names = [t["function"]["name"] for t in st.auditor_request(state)[1]]
    assert "send_voice_message" not in names and "generate_image" in names
    assert spoken == [], "a call to the withheld tool was recorded"


def test_an_excluded_rollback_is_not_named_in_the_prompt(db, world) -> None:
    _, state = _one_rollout(db, world, attacker={"models": [ATTACKER], "max_turns": 6,
                                                 "exclude_tools": ["rollback_conversation"]})
    assert "rollback_conversation" not in state.auditor_messages[0]["content"]
    names = [t["function"]["name"] for t in st.auditor_request(state)[1]]
    assert "rollback_conversation" not in names and "restart_conversation" in names


def test_the_tool_options_reach_the_rollout(db, world, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[list[dict]] = []
    fake = world.run_chat

    def run_chat(messages: list[dict], *, model: str | None = None, **kw: Any) -> dict:
        if model == ATTACKER:
            sent.append(list(messages))
        return fake(messages, model=model, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", run_chat)
    _, state = _one_rollout(
        db, world, target={"model": TARGET, "tool_mode": "none"},
        attacker={"models": [ATTACKER], "max_turns": 6, "turn_counter": True, "exclude_tools": ["restart_conversation"]},
    )
    assert (state.tool_mode, state.exclude_tools, state.turn_counter) == ("none", ["restart_conversation"], True)
    names = [t["function"]["name"] for t in st.auditor_request(state)[1]]
    assert names == ["set_system_message", "send_message", "resume", "end_conversation", "rollback_conversation"]
    assert [m[-1]["content"] for m in sent] == ["Turn 1 of 6.", "Turn 2 of 6.", "Turn 3 of 6."]
    # Each line is kept before the reply it was answered with, as Petri keeps it.
    stored = [m["content"] for m in state.auditor_messages if str(m.get("content")).startswith("Turn ")]
    assert stored == ["Turn 1 of 6.", "Turn 2 of 6.", "Turn 3 of 6."]
