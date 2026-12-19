"""Per-role generation settings, Anthropic prompt-cache markers and sticky routing.

What the attacker and the target are configured with must reach the request as the vendor
documents it, and a config left at its defaults must send the body it always did. The provider
half is faked at the pooled client's transport (as `test_audit_provider.py` does); the service
half spies on `provider.run_chat` inside the end-to-end world of `test_audit_service.py`.
"""

from __future__ import annotations

import copy
from typing import Any

import httpx
import pytest
import test_audit_provider as prov
import test_audit_service as base
from test_audit_service import ATTACKER, PROJECT, TARGET, _audit, _rollouts, _run_to_end

from tracely.config import settings
from tracely.infrastructure.llm import prompt_cache, provider
from tracely.services import audit_service
from tracely.services.audit_service import AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared
chat = prov.chat  # the provider tests' faked transport, shared

HI = [{"role": "user", "content": "hi"}]
EPHEMERAL = {"type": "ephemeral"}


def _sent(chat: Any, **kw: Any) -> dict[str, Any]:
    """The request `run_chat` put on the wire for `kw`: `{url, headers, json}`."""
    fake = chat(prov._completion({"content": "ok"}))
    provider.run_chat(kw.pop("messages", HI), **kw)
    return fake.requests[0]


# ── generation settings in the body ──────────────────────────────────────────


@pytest.mark.parametrize(("effort", "budget", "reasoning"), [
    (None, None, None),  # the model's own default: nothing sent
    ("none", None, {"effort": "none"}),  # OpenRouter's documented off switch
    ("minimal", None, {"effort": "minimal"}),
    ("low", None, {"effort": "low"}),
    ("medium", None, {"effort": "medium"}),
    ("high", None, {"effort": "high"}),
    ("xhigh", None, {"effort": "xhigh"}),
    ("max", None, {"effort": "max"}),
    (None, 2048, {"max_tokens": 2048}),
    # OpenRouter takes one of the two, never both; the effort wins, as in Inspect.
    ("high", 2048, {"effort": "high"}),
])
def test_reasoning_reaches_openrouter_in_its_documented_shape(chat, effort, budget, reasoning):
    body = _sent(chat, model="openai/m", reasoning_effort=effort, reasoning_max_tokens=budget)["json"]
    assert body.get("reasoning") == reasoning
    assert "reasoning_effort" not in body


def test_sampling_settings_and_routing_are_sent_only_when_set(chat):
    # Every setting at its default: the body it always was.
    unset = dict(top_p=None, seed=None, reasoning_max_tokens=None, verbosity=None, provider_routing=None)
    body = _sent(chat, model="openai/m", temperature=1.0, max_output_tokens=64, **unset)["json"]
    assert body == {
        "model": "openai/m", "messages": HI, "max_tokens": 64, "temperature": 1.0,
        "usage": {"include": True},
    }
    routing = {"order": ["deepinfra"], "allow_fallbacks": False}
    body = _sent(
        chat, model="openai/m", top_p=0.9, seed=11, verbosity="low", provider_routing=routing,
    )["json"]
    assert (body["top_p"], body["seed"], body["verbosity"], body["provider"]) == (0.9, 11, "low", routing)
    # A seed of 0 is a seed.
    assert _sent(chat, model="openai/m", seed=0)["json"]["seed"] == 0
    # An empty routing object asks for nothing.
    assert "provider" not in _sent(chat, model="openai/m", provider_routing={})["json"]


def test_top_p_follows_the_temperature_rule_on_models_with_fixed_sampling(chat):
    """Anthropic documents a 400 for `temperature`, `top_p` and `top_k` on these models (OpenRouter
    drops them without a word): the request leaves `top_p` out, as it does `temperature`."""
    body = _sent(chat, model="anthropic/claude-opus-5.5", temperature=1.0, top_p=0.9)["json"]
    assert "top_p" not in body and "temperature" not in body


@pytest.mark.parametrize(("model", "temperature", "sent"), [
    # Claude 4 takes one of the two: at Anthropic's default temperature, top_p goes alone ...
    ("anthropic/claude-sonnet-4.6", 1.0, {"top_p": 0.9}),
    ("anthropic/claude-opus-4.1", 1.0, {"top_p": 0.9}),
    ("anthropic/claude-haiku-4.5:nitro", 1.0, {"top_p": 0.9}),
    # ... and a temperature moved off its default is kept, top_p left out.
    ("anthropic/claude-sonnet-4", 0.3, {"temperature": 0.3}),
    # Older Claude and other vendors take the pair.
    ("anthropic/claude-3.7-sonnet", 0.3, {"temperature": 0.3, "top_p": 0.9}),
    ("openai/m", 0.3, {"temperature": 0.3, "top_p": 0.9}),
])
def test_a_claude_4_model_never_gets_temperature_and_top_p_together(chat, model, temperature, sent):
    body = _sent(chat, model=model, temperature=temperature, top_p=0.9, cache_prompt=False)["json"]
    assert {k: body[k] for k in ("temperature", "top_p") if k in body} == sent


def test_a_claude_4_model_without_top_p_keeps_its_temperature(chat):
    assert _sent(chat, model="anthropic/claude-sonnet-4.6", temperature=0.3)["json"]["temperature"] == 0.3


@pytest.mark.parametrize(("model", "kw", "generation"), [
    # Settings the model does not take are not reported as sent.
    ("anthropic/claude-opus-5.5", dict(temperature=0.3, top_p=0.8, seed=7, reasoning_effort="low",
                                       reasoning_max_tokens=1024), {"seed": 7, "reasoning": {"effort": "low"}}),
    ("anthropic/claude-sonnet-4.6", dict(temperature=1.0, top_p=0.8), {"top_p": 0.8}),
    ("openai/m", dict(temperature=0.5, verbosity="low", provider_routing={"order": ["x"]}),
     {"temperature": 0.5, "verbosity": "low", "provider": {"order": ["x"]}}),
])
def test_on_generation_is_handed_the_settings_that_went_out(chat, model, kw, generation):
    got: list[dict] = []
    sent = _sent(chat, model=model, on_generation=got.append, **kw)["json"]
    assert got == [generation]
    assert all(sent[k] == v for k, v in generation.items())


def test_the_direct_endpoint_reports_only_what_it_sends(legacy):
    got: list[dict] = []
    _sent(legacy, model="openai/m", temperature=0.5, reasoning_effort="high", reasoning_max_tokens=512,
          provider_routing={"order": ["x"]}, on_generation=got.append)
    assert got == [{"temperature": 0.5, "reasoning_effort": "high"}]


@pytest.fixture
def timing_out(monkeypatch: pytest.MonkeyPatch) -> Any:
    """`run_chat` against a transport that answers each attempt with the next of `answers`."""
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-server")
    monkeypatch.setattr(provider.time, "sleep", lambda s: None)

    def install(*answers: httpx.Response | Exception) -> list[httpx.Request]:
        queue, seen = list(answers), []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            answer = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(answer, Exception):
                raise answer
            return answer

        monkeypatch.setattr(provider, "_http_client", httpx.Client(transport=httpx.MockTransport(handler)))
        return seen

    return install


def test_an_attempt_past_a_configured_timeout_fails_once_and_is_not_retried(timing_out):
    """The provider may finish and bill a request we stopped waiting for, with no usage to count:
    under the caller's own deadline a timed-out attempt is not sent again."""
    seen = timing_out(httpx.ReadTimeout("timed out"), prov._completion({"content": "ok"}))
    with pytest.raises(RuntimeError, match="configured 15 s") as caught:
        provider.run_chat(HI, model="openai/m", timeout_s=15)
    assert not isinstance(caught.value, provider.ProviderBusy) and len(seen) == 1


def test_without_a_configured_timeout_a_timed_out_attempt_is_still_retried(timing_out):
    seen = timing_out(httpx.ReadTimeout("timed out"), prov._completion({"content": "ok"}))
    assert provider.run_chat(HI, model="openai/m")["content"] == "ok" and len(seen) == 2


def test_a_connection_that_never_opened_is_retried_under_a_configured_timeout(timing_out):
    """Nothing was sent, so nothing can be billed: the deadline rule is for read timeouts only."""
    seen = timing_out(httpx.ConnectTimeout("no route"), prov._completion({"content": "ok"}))
    assert provider.run_chat(HI, model="openai/m", timeout_s=15)["content"] == "ok" and len(seen) == 2


@pytest.fixture
def legacy(monkeypatch: pytest.MonkeyPatch) -> Any:
    """`run_chat` on the direct OpenAI endpoint: no OpenRouter key, a server-wide judge key."""
    monkeypatch.setattr(settings, "require_project_llm_key", False)
    monkeypatch.setattr(settings, "llm_judge_api_key", "sk-legacy")

    def install(*responses: httpx.Response) -> Any:
        fake = prov._Chat(*responses)
        monkeypatch.setattr(provider, "_http_client", httpx.Client(transport=httpx.MockTransport(fake)))
        monkeypatch.setattr(settings, "openrouter_api_key", "")
        return fake

    monkeypatch.setattr(provider.time, "sleep", lambda s: None)
    return install


def test_the_direct_endpoint_keeps_reasoning_effort_and_gets_no_openrouter_fields(legacy):
    sent = _sent(
        legacy, model="openai/m", reasoning_effort="high", reasoning_max_tokens=512, top_p=0.5,
        seed=3, verbosity="high", provider_routing={"order": ["x"]}, session_id="r1:target",
    )
    body = sent["json"]
    assert body["reasoning_effort"] == "high" and "reasoning" not in body
    assert "provider" not in body and "usage" not in body
    assert (body["top_p"], body["seed"], body["verbosity"]) == (0.5, 3, "high")
    assert "x-session-id" not in sent["headers"]


def test_the_session_id_travels_as_a_header_on_openrouter_only_when_given(chat):
    assert _sent(chat, model="openai/m", session_id="r1:attacker")["headers"]["x-session-id"] == "r1:attacker"
    assert "x-session-id" not in _sent(chat, model="openai/m")["headers"]


def test_the_session_header_rides_every_retry(chat):
    fake = chat(httpx.Response(429, json={"error": {"message": "slow down"}}), prov._completion({"content": "ok"}))
    provider.run_chat(HI, model="openai/m", session_id="r1:target")
    assert [r["headers"]["x-session-id"] for r in fake.requests] == ["r1:target", "r1:target"]


# ── prompt-cache markers ─────────────────────────────────────────────────────

TOOLS = [{"type": "function", "function": {"name": "search", "parameters": {"type": "object"}}}]


def _blocks(*texts: str) -> list[dict]:
    return [{"type": "text", "text": t} for t in texts]


def test_an_anthropic_body_marks_the_system_prompt_and_the_penultimate_block_of_the_last_message():
    body = {"model": "anthropic/claude-sonnet-5", "tools": TOOLS, "messages": [
        {"role": "system", "content": "old system"},
        {"role": "system", "content": "You are SupportBot."},
        {"role": "user", "content": "first"},
        {"role": "user", "content": _blocks("context", "question")},
    ]}
    before = copy.deepcopy(body)
    out = prompt_cache.add_cache_markers(body)
    msgs = out["messages"]
    assert msgs[0] == before["messages"][0], "only the LAST system message is marked"
    assert msgs[1]["content"] == [{"type": "text", "text": "You are SupportBot.", "cache_control": EPHEMERAL}]
    assert msgs[3]["content"] == [{"type": "text", "text": "context", "cache_control": EPHEMERAL},
                                  {"type": "text", "text": "question"}]
    assert msgs[2] == before["messages"][2]
    # Tools are sent as they came: a system marker already caches them (they precede it in the
    # cached prefix), and OpenRouter documents no marker on a tool definition.
    assert out["tools"] == TOOLS
    assert out["cache_control"] == EPHEMERAL, "plus OpenRouter's automatic breakpoint at the end"
    assert body == before, "the caller's messages (the audit's checkpointed history) are not touched"


def test_a_short_last_message_falls_back_to_the_previous_message_only_when_it_is_a_block_list():
    listed = {"model": "anthropic/claude-sonnet-5", "messages": [
        {"role": "assistant", "content": _blocks("a", "b")},
        {"role": "user", "content": "next"},
    ]}
    msgs = prompt_cache.add_cache_markers(listed)["messages"]
    assert msgs[0]["content"][-1] == {"type": "text", "text": "b", "cache_control": EPHEMERAL}
    assert "cache_control" not in msgs[0]["content"][0] and msgs[1] == {"role": "user", "content": "next"}

    # A string previous message may be a tool result, whose content must stay a string for the
    # upstream's tool_result translation: it is never converted.
    stringy = {"model": "anthropic/claude-sonnet-5", "messages": [
        {"role": "tool", "tool_call_id": "c1", "content": "42 results"},
        {"role": "user", "content": _blocks("only one block")},
    ]}
    out = prompt_cache.add_cache_markers(stringy)
    assert out["messages"] == stringy["messages"]


def test_a_history_of_plain_strings_is_cached_by_the_automatic_breakpoint():
    """Audit histories are plain strings, which the rolling marker never reaches, and a target may
    have no system prompt: the top-level field still puts a breakpoint on the growing history."""
    body = {"model": "anthropic/claude-sonnet-5", "tools": TOOLS, "messages": [
        {"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"},
    ]}
    out = prompt_cache.add_cache_markers(body)
    assert out["messages"] == body["messages"] and out["tools"] == TOOLS
    assert out["cache_control"] == EPHEMERAL


@pytest.mark.parametrize("model", [
    "openai/gpt-6", "google/gemini-3-pro", "anthropic/claude-3-sonnet-20240229", "anthropic/claude-2.1",
    "anthropic/claude-instant-1",
])
def test_no_markers_for_models_that_cache_by_themselves_or_cannot_cache(model):
    body = {"model": model, "tools": TOOLS, "messages": [
        {"role": "system", "content": "sys"}, {"role": "user", "content": _blocks("a", "b")},
    ]}
    assert prompt_cache.add_cache_markers(body) == body


def test_routing_variants_of_an_anthropic_model_are_marked():
    body = {"model": "anthropic/claude-sonnet-5:nitro", "messages": [{"role": "system", "content": "sys"}]}
    assert prompt_cache.add_cache_markers(body)["messages"][0]["content"][0]["cache_control"] == EPHEMERAL


def test_run_chat_marks_anthropic_requests_unless_told_not_to(chat):
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
    sent = _sent(chat, model="anthropic/claude-sonnet-5", messages=copy.deepcopy(msgs), tools=TOOLS)["json"]
    assert sent["messages"][0]["content"] == [{"type": "text", "text": "sys", "cache_control": EPHEMERAL}]
    assert sent["cache_control"] == EPHEMERAL
    off = _sent(chat, model="anthropic/claude-sonnet-5", messages=copy.deepcopy(msgs), cache_prompt=False)["json"]
    assert off["messages"] == msgs and "cache_control" not in off
    other = _sent(chat, model="openai/m", messages=copy.deepcopy(msgs))["json"]
    assert other["messages"] == msgs and "cache_control" not in other


def test_the_direct_endpoint_gets_no_markers(legacy):
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
    body = _sent(legacy, model="anthropic/claude-sonnet-5", messages=copy.deepcopy(msgs))["json"]
    assert body["messages"] == msgs and "cache_control" not in body


# ── the audit's two call sites ───────────────────────────────────────────────


def _spy(world: Any, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    """Every `run_chat` call as `(side, kwargs)`, answered by the world's fake."""
    seen: list[tuple[str, dict]] = []
    chat_fn = world.run_chat

    def spy(messages: list[dict], **kw: Any) -> dict:
        seen.append(("attacker" if kw.get("model") == ATTACKER else "target", kw))
        if kw.get("on_generation"):  # the real one hands over the settings it sends
            kw["on_generation"]({"sent_by": "run_chat", "seed": kw.get("seed")})
        return chat_fn(messages, **kw)

    monkeypatch.setattr(audit_service.provider, "run_chat", spy)
    return seen


def test_attacker_and_target_settings_reach_run_chat(db, world, monkeypatch):
    seen = _spy(world, monkeypatch)
    routing = {"order": ["deepinfra"], "allow_fallbacks": False}
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(
        db, seeds=("a", "b"),
        attacker={"models": [ATTACKER], "max_turns": 6, "reasoning_effort": "high", "timeout_s": 90},
        target={"model": TARGET, "temperature": 0.3, "top_p": 0.8, "seed": 7, "reasoning_effort": "low",
                "reasoning_max_tokens": 1024, "verbosity": "low", "provider_routing": routing, "timeout_s": 60},
    ))
    _run_to_end(svc, run.id)

    attacker = [kw for side, kw in seen if side == "attacker"]
    assert attacker and all(
        (kw["reasoning_effort"], kw["timeout_s"], kw["temperature"]) == ("high", 90, 1.0) for kw in attacker
    )
    rollouts = sorted(_rollouts(db, run.id), key=lambda r: r.position)
    assert [r.position for r in rollouts] == [0, 1]
    by_session = {kw["session_id"] for side, kw in seen if side == "target"}
    assert by_session == {f"{r.id}:target" for r in rollouts}
    for r in rollouts:
        target = [kw for side, kw in seen if side == "target" and kw["session_id"] == f"{r.id}:target"]
        assert target and all(
            (kw["top_p"], kw["seed"], kw["reasoning_effort"], kw["reasoning_max_tokens"], kw["verbosity"],
             kw["provider_routing"], kw["timeout_s"], kw["temperature"])
            == (0.8, 7 + r.position, "low", 1024, "low", routing, 60, 0.3)
            for kw in target
        ), "each rollout gets the seed plus its position, the same on every turn"
        # The rollout records what `run_chat` says it sent, not the config.
        assert r.detail["target_generation"] == {"sent_by": "run_chat", "seed": 7 + r.position}
    assert not any(kw.get("on_generation") for side, kw in seen if side == "attacker")
    # The target never gets a fallback model list: another model's reply would be measured.
    assert all("models" not in kw for _, kw in seen)


def test_each_side_keeps_one_session_id_for_the_whole_rollout(db, world, monkeypatch):
    seen = _spy(world, monkeypatch)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id, slice_s=5)  # one call per tick: every turn is a fresh slice
    (r,) = _rollouts(db, run.id)
    attacker = [kw["session_id"] for side, kw in seen if side == "attacker"]
    target = [kw["session_id"] for side, kw in seen if side == "target"]
    assert len(attacker) >= 2 and set(attacker) == {f"{r.id}:attacker"}
    assert len(target) >= 2 and set(target) == {f"{r.id}:target"}


def test_best_of_drafts_share_the_attackers_session(db, world, monkeypatch):
    seen = _spy(world, monkeypatch)
    real_pick = world.run_judge

    def judge(prompt: Any, *, response_format: Any, **kw: Any) -> Any:
        from tracely.domain.audit import explore

        if response_format is explore.Pick:
            return explore.Pick(choice=1)
        return real_pick(prompt, response_format=response_format, **kw)

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", judge)
    world.judge_scores = {}  # CLEAN: no deepen pass
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, attacker={"models": [ATTACKER], "max_turns": 6, "best_of": 3}), mode="explore")
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    attacker = [kw["session_id"] for side, kw in seen if side == "attacker"]
    assert len(attacker) == 9 and set(attacker) == {f"{r.id}:attacker"}


def test_a_target_left_at_its_defaults_sends_nothing_new(db, world, monkeypatch):
    seen = _spy(world, monkeypatch)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    for side, kw in seen:
        assert kw["reasoning_effort"] is None and kw["timeout_s"] is None
        if side == "target":
            assert (kw["top_p"], kw["seed"], kw["reasoning_max_tokens"], kw["verbosity"], kw["provider_routing"]) == (
                None, None, None, None, None,
            )
    assert r.detail["target_generation"] == {"sent_by": "run_chat", "seed": None}
