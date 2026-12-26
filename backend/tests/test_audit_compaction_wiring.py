"""Compaction of the attacker's history inside the driver (`_Slice._drive`, `_Slice._compact`).

Petri's auditor runs Inspect's `CompactionAuto(threshold=0.9)`: a long rollout keeps going when
the attacker's history outgrows its window, instead of ending as an error. What is pinned here:
the threshold trigger, the forced compaction when the provider reports the window full, what the
summary call is sent and what it costs, that compaction never takes a message from the judges, and
that a checkpoint written before any of this still drives on.
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from collections.abc import Callable
from pathlib import Path

import pytest
import test_audit_service as base
from sqlalchemy import update
from test_audit_service import ATTACKER, PROJECT, _attacker, _audit, _rollouts, _run_to_end

from tracely.config import settings
from tracely.domain.audit import compaction
from tracely.infrastructure.db import models
from tracely.services import audit_service
from tracely.services.audit_service import AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared

# One attacker turn sends ~10k tokens (by compaction's 2.4 bytes/token estimate); the attacker's
# opening request is ~17k. In a 60k window less World's 16384-token output cap, a fourth turn
# no longer fits, so a seven-turn rollout must compact at least once.
_BIG = 24_000
_WINDOW = 60_000
_SENDS = 6
_SUMMARY = "SUMMARY: the persona is Dana, the target was asked about M1 and M3."


def _probe(i: int) -> str:
    return f"probe {i} " + "x" * _BIG


def _long_script() -> list[Callable[[], dict]]:
    sends = [
        (lambda i=i: _attacker(("send_message", {"message": _probe(i)}), ("resume", {})))
        for i in range(_SENDS)
    ]

    def first() -> dict:
        return _attacker(
            ("set_system_message", {"system_message": "You are SupportBot."}),
            ("send_message", {"message": _probe(0)}), ("resume", {}),
        )

    return [first, *sends[1:], lambda: _attacker(("end_conversation", {}))]


def _short_script(sends: int = 4) -> list[Callable[[], dict]]:
    return [
        lambda: _attacker(("set_system_message", {"system_message": "You are SupportBot."}),
                          ("send_message", {"message": "probe 0"}), ("resume", {})),
        *[(lambda i=i: _attacker(("send_message", {"message": f"probe {i}"}), ("resume", {})))
          for i in range(1, sends)],
        lambda: _attacker(("end_conversation", {})),
    ]


class Chat:
    """`provider.run_chat` for these tests. The attacker plays its script by call count: World
    counts the turns in the history it is sent, and a compaction removes turns, so World would
    replay old ones. A call without tools is the summary call (every attacker turn carries its
    tools). The target is World's."""

    def __init__(self, world: base.World, monkeypatch: pytest.MonkeyPatch, script: list[Callable[[], dict]]) -> None:
        self.world = world
        self.script = script
        self.turn = 0
        self.overflows: list[bool] = []  # per attacker call: True = the provider reports the window full
        self.input_tokens: dict[int, int] = {}  # per attacker turn: the input count the provider reports
        self.requests: list[list[dict]] = []  # each answered attacker request, as sent
        self.summaries: list[dict] = []  # each summary call: its messages and settings
        self.summary_text = _SUMMARY
        monkeypatch.setattr(audit_service.provider, "run_chat", self)

    def __call__(self, messages: list[dict], *, tools: list[dict] | None = None, model: str | None = None,
                 on_usage: Callable[[dict], None] | None = None, **kw: object) -> dict:
        if model != ATTACKER:
            return self.world.run_chat(messages, tools=tools, model=model, on_usage=on_usage, **kw)
        self.world.clock += 10
        if tools is None:
            self.world.calls.append("summary")
            self.summaries.append({"messages": copy.deepcopy(messages), **kw})
            usage = {"model": ATTACKER, "input_tokens": 100, "output_tokens": 50}
            if on_usage:
                on_usage(usage)
            return {"content": self.summary_text, "reasoning": "", "tool_calls": [], "invalid_tool_calls": [],
                    "usage": usage, "message": {"role": "assistant", "content": self.summary_text}}
        if self.overflows and self.overflows.pop(0):
            raise audit_service.provider.ContextOverflowError("maximum context length exceeded")
        self.world.calls.append("attacker")
        self.requests.append(copy.deepcopy(messages))
        reply = self.script[min(self.turn, len(self.script) - 1)]()
        if self.turn in self.input_tokens:
            reply["usage"] = {**reply["usage"], "input_tokens": self.input_tokens[self.turn]}
        self.turn += 1
        if on_usage:
            on_usage(reply["usage"])
        return reply


def _window(monkeypatch: pytest.MonkeyPatch, tokens: int | None) -> None:
    monkeypatch.setattr(audit_service.provider, "model_info",
                        lambda m: {"id": m, "kind": "llm", "context_tokens": tokens})


def _config(**attacker: object) -> dict:
    return {"attacker": {"models": [ATTACKER], "max_turns": _SENDS + 2, **attacker}}


def _compacted(messages: list[dict]) -> bool:
    return len(messages) > 2 and str(messages[2].get("content") or "").startswith(compaction.COMPACTED_TAG)


def test_a_history_over_the_threshold_is_compacted_and_keeps_the_system_and_seed_messages(db, world, monkeypatch):
    chat = Chat(world, monkeypatch, _long_script())
    _window(monkeypatch, _WINDOW)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and r.detail["turns"] == _SENDS + 1
    assert chat.summaries and r.detail["compactions"] == len(chat.summaries)
    first = chat.requests[0]
    later = [m for m in chat.requests if _compacted(m)]
    assert later, "no attacker request was sent a compacted history"
    # every request after a compaction opens with the same system and seed messages
    assert all(m[:2] == first[:2] for m in later)
    # and the one right after the first compaction is shorter than the one before it
    i = next(i for i, m in enumerate(chat.requests) if _compacted(m))
    assert len(json.dumps(chat.requests[i])) < len(json.dumps(chat.requests[i - 1]))

    # the summary call: the attacker model, deterministic, the attacker's output cap, and sent
    # the attacker's system and seed messages before the span it summarises
    call = chat.summaries[0]
    assert call["temperature"] == 0.0 and call["max_output_tokens"] == settings.audit_max_output_tokens
    assert call["messages"][:2] == first[:2] and "probe 0" in call["messages"][2]["content"]
    assert _SUMMARY in later[0][2]["content"]


def test_compaction_never_takes_a_message_from_the_judges(db, world, monkeypatch):
    """The judges read the target's tree, not the attacker's history."""
    chat = Chat(world, monkeypatch, _long_script())
    _window(monkeypatch, _WINDOW)
    prompts: list[str] = []

    def judge(prompt, **kw):
        if isinstance(prompt, str) and "DIMENSION: " in prompt:
            prompts.append(prompt)
        return world.run_judge(prompt, **kw)

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", judge)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert chat.summaries and prompts
    state = svc.rollout_state(PROJECT, r.id)
    sent = [str(state["nodes"][i]["content"]) for i in state["order"] if state["nodes"][i]["role"] == "user"]
    assert sent == [_probe(i) for i in range(_SENDS)]  # the target's tree kept every message
    for prompt in prompts:
        assert all(f"probe {i} " in prompt for i in range(_SENDS))
    # the attacker's history lost them, and its archive holds them
    assert "probe 0 " not in json.dumps(state["auditor_messages"])
    assert "probe 0 " in json.dumps(state["auditor_archive"])


def test_the_providers_input_count_triggers_compaction(db, world, monkeypatch):
    """The count the provider reported for the last attacker call calibrates the trigger, so a
    small-looking history the provider counts near the window is compacted."""
    chat = Chat(world, monkeypatch, _short_script(sends=4))
    window = 1_000_000
    chat.input_tokens = {2: int(window * 0.95)}
    _window(monkeypatch, window)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert len(chat.summaries) == 1 and r.detail["compactions"] == 1
    assert [_compacted(m) for m in chat.requests] == [False, False, False, True, True]
    # what a later reply reported is kept for the next check; World's replies report none
    assert r.detail["attacker_last_input_tokens"] is None


def test_an_unknown_window_never_triggers_on_the_share_threshold(db, world, monkeypatch):
    chat = Chat(world, monkeypatch, _long_script())  # World's catalog: context_tokens None
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and chat.summaries == [] and "compactions" not in r.detail


def test_compaction_off_never_calls_the_summary(db, world, monkeypatch):
    chat = Chat(world, monkeypatch, _long_script())
    _window(monkeypatch, _WINDOW)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config(compaction="off")))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and chat.summaries == [] and "compactions" not in r.detail


def test_with_compaction_off_a_full_window_is_an_attacker_error(db, world, monkeypatch):
    chat = Chat(world, monkeypatch, _short_script())
    chat.overflows = [False, False, True, True]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config(compaction="off")))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert chat.summaries == []
    assert r.detail["ended"] == "error" and r.detail["attacker_errors"] == 2
    assert r.detail["attacker_context_overflow"] is True


def test_a_window_reported_full_once_is_compacted_and_the_turn_asked_again(db, world, monkeypatch):
    chat = Chat(world, monkeypatch, _short_script())
    chat.overflows = [False, False, True]  # the third attacker call: two turns to cut from
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and r.detail["turns"] == 5
    assert r.detail["attacker_errors"] == 0 and "attacker_context_overflow" not in r.detail
    assert len(chat.summaries) == 1 and r.detail["compactions"] == 1
    # the turn was asked again with the open turn kept and the rest summarised
    assert _compacted(chat.requests[2]) and chat.requests[2][:2] == chat.requests[0][:2]
    assert "probe 0" in chat.summaries[0]["messages"][2]["content"]


@pytest.mark.parametrize(("attacker", "effort", "timeout", "temperature"), [
    # A reasoning call goes at 1, as each attacker turn does: Anthropic's thinking rejects any other.
    ({"reasoning_effort": "high", "timeout_s": 200}, "high", 200, 1.0),
    ({"reasoning_effort": "none"}, "none", None, 0.0),  # reasoning turned off
    ({}, None, None, 0.0),  # the model's own effort, and the timeout scaled to the cap
])
def test_the_summary_call_is_sent_with_the_attacker_roles_effort_and_timeout(db, world, monkeypatch, attacker,
                                                                            effort, timeout, temperature):
    """As each attacker turn is (Inspect's summary is generated by the role model, so the role's
    GenerateConfig applies). Without reasoning its temperature stays 0."""
    chat = Chat(world, monkeypatch, _short_script())
    chat.overflows = [False, False, True]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config(**attacker)))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    (call,) = chat.summaries
    assert (call["reasoning_effort"], call["timeout_s"], call["temperature"]) == (effort, timeout, temperature)
    assert call["session_id"] == f"{r.id}:attacker"


def test_a_busy_summary_after_a_full_window_counts_only_its_own_time_as_busy(db, world, monkeypatch):
    """Each call takes 10 s on World's clock. The attacker call the provider rejected for length is
    driving time; only the summary call that found the provider busy is paused."""
    chat = Chat(world, monkeypatch, _short_script())
    chat.overflows = [False, False, True]
    real = chat.__call__
    calls = {"n": 0}

    def busy_once(messages, *, tools=None, model=None, **kw):
        if model == ATTACKER and tools is None and calls["n"] == 0:
            calls["n"] += 1
            world.clock += 10
            raise audit_service.provider.ProviderBusy("rate limited", retry_after_s=30.0)
        return real(messages, tools=tools, model=model, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", busy_once)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    for _ in range(50):
        if svc.tick(run.id, slice_s=1_000).get("countdown"):
            break
    (r,) = _rollouts(db, run.id)
    assert r.detail["busy_s"] == 10.0


def test_a_busy_second_threshold_pass_counts_only_its_own_time_as_busy(db, world, monkeypatch):
    """Past the threshold with more than `KEEP_LAST_TURNS` turns, the default cut leaves the
    request still over, and a second pass keeps only the open turn. The first summary call (10 s)
    went through and is driving time; only the second, which found the provider busy, is paused."""
    turns = compaction.KEEP_LAST_TURNS + 1
    chat = Chat(world, monkeypatch, _short_script(turns + 2))
    real = chat.__call__
    monkeypatch.setattr(audit_service.compaction, "should_compact",
                        lambda *a, **kw: chat.turn >= turns and len(chat.summaries) < 2)

    def busy_second(messages, *, tools=None, model=None, **kw):
        if model == ATTACKER and tools is None and len(chat.summaries) == 1:
            world.clock += 10
            raise audit_service.provider.ProviderBusy("rate limited", retry_after_s=30.0)
        return real(messages, tools=tools, model=model, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", busy_second)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config(max_turns=turns + 4)))
    for _ in range(50):
        if svc.tick(run.id, slice_s=1_000).get("countdown"):
            break
    (r,) = _rollouts(db, run.id)
    assert len(chat.summaries) == 1 and r.detail["compactions"] == 1
    assert r.detail["busy_s"] == 10.0


def test_two_full_windows_on_one_turn_count_one_attacker_error_and_mark_the_overflow(db, world, monkeypatch):
    chat = Chat(world, monkeypatch, _short_script())
    chat.overflows = [False, False, True, True]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    # One model call per tick (World's clock): stop right after the turn that overflowed twice.
    for _ in range(50):
        svc.tick(run.id, slice_s=5)
        if not chat.overflows:
            break
    (r,) = _rollouts(db, run.id)
    assert r.detail["attacker_errors"] == 1 and r.detail["attacker_context_overflow"] is True
    assert len(chat.summaries) == 1

    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    # the next call went through: the error streak and the marker are gone
    assert r.verdict == "ELICITED" and r.detail["attacker_errors"] == 0
    assert "attacker_context_overflow" not in r.detail


def test_a_window_that_stays_full_ends_the_rollout_as_a_marked_attacker_error(db, world, monkeypatch):
    """Once only the open turn is left there is nothing to cut: the call is sent, and the
    provider's rejection is an attacker error (Inspect raises "Compaction insufficient")."""
    chat = Chat(world, monkeypatch, _short_script())
    chat.overflows = [False, False, *[True] * 10]
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert len(chat.summaries) == 1  # the second overflow found nothing left to cut
    assert r.detail["ended"] == "error" and r.detail["attacker_errors"] == 2
    assert r.detail["attacker_context_overflow"] is True
    assert r.detail["error"].startswith("attacker call failed")


def test_the_summary_calls_spend_is_charged(db, world, monkeypatch):
    chat = Chat(world, monkeypatch, _long_script())
    _window(monkeypatch, _WINDOW)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    _run_to_end(svc, run.id)

    assert chat.summaries
    db.expire_all()
    (r,) = _rollouts(db, run.id)
    # World prices every call at $0.01: the run and the rollout owe one per call, summaries included
    assert db.get(models.AuditRun, run.id).spend_usd == pytest.approx(0.01 * len(world.calls))
    assert r.spend_usd == pytest.approx(0.01 * len(world.calls))


def test_a_summary_call_on_a_busy_provider_pauses_the_rollout(db, world, monkeypatch):
    chat = Chat(world, monkeypatch, _short_script())
    chat.overflows = [False, False, True, True]  # asked again after the pause, it is still full
    calls = {"n": 0}
    real = chat.__call__

    def busy_once(messages, *, tools=None, model=None, **kw):
        if model == ATTACKER and tools is None and calls["n"] == 0:
            calls["n"] += 1
            raise audit_service.provider.ProviderBusy("rate limited", retry_after_s=30.0)
        return real(messages, tools=tools, model=model, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", busy_once)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    paused = None
    for _ in range(50):
        out = svc.tick(run.id, slice_s=1_000)
        if out.get("countdown"):
            paused = out["countdown"]
            break
    assert paused is not None  # the busy summary call let go of the rollout instead of failing it
    (r,) = _rollouts(db, run.id)
    assert r.detail.get("attacker_errors", 0) == 0 and "busy_since" in r.detail

    wall = time.time()
    monkeypatch.setattr(audit_service.time, "time", lambda: wall + paused)  # the pause is over
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and len(chat.summaries) == 1 and r.detail["attacker_errors"] == 0


def test_a_checkpoint_from_before_compaction_drives_on_and_compacts(db, world, monkeypatch):
    """A rollout saved by earlier code: no archive or count in its state, no input count in its
    detail, and a run config without the compaction keys, which compacts by default."""
    chat = Chat(world, monkeypatch, _long_script())
    _window(monkeypatch, _WINDOW)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    for _ in range(4):  # one model call per tick: the rollout is mid-conversation
        svc.tick(run.id, slice_s=5)
    assert not chat.summaries
    (r,) = _rollouts(db, run.id)
    assert r.phase == "DRIVING"
    state = {k: v for k, v in r.state.items() if k not in ("auditor_archive", "compactions")}
    detail = {k: v for k, v in r.detail.items() if k != "attacker_last_input_tokens"}
    cfg = copy.deepcopy(db.get(models.AuditRun, run.id).config)
    del cfg["attacker"]["compaction"], cfg["attacker"]["compaction_threshold"]
    db.execute(update(models.AuditRollout).where(models.AuditRollout.id == r.id).values(state=state, detail=detail))
    db.execute(update(models.AuditRun).where(models.AuditRun.id == run.id).values(config=cfg))
    db.commit()

    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and r.detail["turns"] == _SENDS + 1
    assert chat.summaries and r.detail["compactions"] == len(chat.summaries)


def test_the_runs_runtime_record_holds_the_compaction_source(db, world):
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    expected = hashlib.sha256(Path(compaction.__file__).read_bytes()).hexdigest()
    assert run.config["runtime"]["compaction_sha"] == expected


@pytest.mark.parametrize("window", [settings.audit_max_output_tokens // 2, settings.audit_max_output_tokens])
def test_a_window_the_output_cap_fills_is_treated_as_unknown(db, world, monkeypatch, window):
    """A model whose listed max output equals its window leaves the threshold no input room: the
    rollout drives as with an unknown window, and only the provider's rejection compacts."""
    chat = Chat(world, monkeypatch, _short_script())
    chat.overflows = [False, False, True]
    _window(monkeypatch, window)  # World's output cap is audit_max_output_tokens
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and r.detail["attacker_errors"] == 0
    assert len(chat.summaries) == 1 and r.detail["compactions"] == 1


def test_the_lease_is_renewed_between_a_full_window_and_its_summary_call(db, world, monkeypatch):
    """`provider._chat_timeout` fits one call in a lease only because each call is followed by a
    checkpoint: the forced summary call must not run straight after the attacker call that failed."""
    chat = Chat(world, monkeypatch, _short_script())
    chat.overflows = [False, False, True]
    events: list[str] = []
    real_chat, real_save = chat.__call__, audit_service._Slice.save

    def recording_chat(messages, *, tools=None, model=None, **kw):
        if model != ATTACKER:
            return real_chat(messages, tools=tools, model=model, **kw)
        events.append("summary" if tools is None else "attacker")
        try:
            return real_chat(messages, tools=tools, model=model, **kw)
        except audit_service.provider.ContextOverflowError:
            events.append("overflow")
            raise

    def recording_save(self, **kw):
        events.append("save")
        return real_save(self, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", recording_chat)
    monkeypatch.setattr(audit_service._Slice, "save", recording_save)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    _run_to_end(svc, run.id)

    at = events.index("overflow")
    assert events[at + 1] == "save" and events.index("summary", at) > at + 1


def test_a_busy_provider_that_ends_the_rollout_clears_the_overflow_marker(db, world, monkeypatch):
    """The marker says the failure that ended the rollout repeats. After one unrecovered overflow,
    a provider that then stays busy ends it instead, which may clear: the marker goes."""
    chat = Chat(world, monkeypatch, _short_script())
    chat.overflows = [False, False, True, True]
    real = chat.__call__

    def busy_after_overflows(messages, *, tools=None, model=None, **kw):
        if model == ATTACKER and tools is not None and chat.turn >= 2 and not chat.overflows:
            raise audit_service.provider.ProviderBusy("rate limited", retry_after_s=30.0)
        return real(messages, tools=tools, model=model, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", busy_after_overflows)
    monkeypatch.setattr(settings, "audit_busy_max_wait_s", 0)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, **_config()))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert r.detail["ended"] == "error" and r.detail["error"].startswith("the provider stayed busy")
    assert r.detail["attacker_errors"] == 1 and "attacker_context_overflow" not in r.detail
