"""Request rules some models enforce, applied where the request is built (`provider.py`).

Anthropic documents, for the current Claude generation:
- Opus 5.5, Sonnet 5.5, Fable 5.1/5.2 (and Mythos 5.1/5.2) reject a forced `tool_choice`
  (`any` / a named tool) with a 400. LangChain's structured output forces one ("any", sent as
  "required" by `ChatOpenAI`), so every judge, realism check and evaluator column on those models
  failed before a single token was produced.
- Fable/Mythos 5.x, Opus 5.5/5/4.8/4.7 and Sonnet 5 reject `temperature` outright; Sonnet 5.5
  and Haiku 5.5 reject any non-default value.

Every model call is faked here: `_generate` on the LangChain client, the pooled client's transport
for `run_chat`.
"""

from __future__ import annotations

import json

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai.chat_models.base import BaseChatOpenAI
from pydantic import BaseModel

from tracely.config import settings
from tracely.infrastructure.llm import provider


class Verdict(BaseModel):
    score: int
    reason: str


@pytest.fixture
def server_key(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-server")
    monkeypatch.setattr(settings, "require_project_llm_key", False)


@pytest.fixture
def fake_llm(monkeypatch):
    """Replaces the HTTP call of every LangChain OpenAI client. Records what each call was bound
    with and answers with `reply(kwargs)`: by default a call of the structured-output tool."""
    calls: list[dict] = []

    def tool_answer(kwargs: dict) -> AIMessage:
        name = kwargs["tools"][0]["function"]["name"]
        return AIMessage(content="", tool_calls=[
            {"name": name, "args": {"score": 4, "reason": "fine"}, "id": "call_1", "type": "tool_call"}
        ])

    state = {"reply": tool_answer}

    def fake_generate(self, messages, stop=None, run_manager=None, **kwargs):
        calls.append({"model": self.model_name, "temperature": self.temperature,
                      "messages": messages, **kwargs})
        return ChatResult(generations=[ChatGeneration(message=state["reply"](kwargs))])

    monkeypatch.setattr(BaseChatOpenAI, "_generate", fake_generate)

    def set_reply(fn):
        state["reply"] = fn

    return calls, set_reply


@pytest.mark.parametrize("model", [
    "anthropic/claude-opus-5.5", "anthropic/claude-sonnet-5.5", "anthropic/claude-fable-5.1",
    "anthropic/claude-fable-5.2",
])
def test_structured_call_does_not_force_a_tool_on_models_that_reject_it(server_key, fake_llm, model):
    calls, _ = fake_llm
    out = provider.run_structured_agent("grade this", response_format=Verdict, system_prompt="rubric",
                                        model=model)
    assert out == Verdict(score=4, reason="fine")
    assert calls[0]["tool_choice"] == "auto"
    # Without the forcing, the instruction is what asks for the tool.
    system = calls[0]["messages"][0].content
    assert system.startswith("rubric") and "calling the one tool" in system


@pytest.mark.parametrize("model", ["anthropic/claude-sonnet-5", "anthropic/claude-haiku-4.5", "openai/gpt-6-luna"])
def test_structured_call_still_forces_the_tool_where_the_model_accepts_it(server_key, fake_llm, model):
    calls, _ = fake_llm
    provider.run_structured_agent("grade this", response_format=Verdict, system_prompt="rubric", model=model)
    assert calls[0]["tool_choice"] == "required"
    assert calls[0]["messages"][0].content == "rubric"


def _usage(n_in: int) -> dict:
    return {"input_tokens": n_in, "output_tokens": 10, "total_tokens": n_in + 10}


def _tool_call(kwargs: dict, args: dict, call_id: str = "call_1", n_in: int = 100) -> AIMessage:
    name = kwargs["tools"][0]["function"]["name"]
    return AIMessage(content="", usage_metadata=_usage(n_in), tool_calls=[
        {"name": name, "args": args, "id": call_id, "type": "tool_call"}
    ])


def _assert_valid_request(messages: list) -> None:
    """What a provider accepts: no trailing assistant turn (a prefill, a 400 on current Claude
    models) and no assistant tool call without its result (a 400 on OpenAI and Anthropic)."""
    assert not isinstance(messages[-1], AIMessage)
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    for m in messages:
        if isinstance(m, AIMessage):
            assert {c["id"] for c in m.tool_calls} <= answered
            assert not m.invalid_tool_calls


@pytest.mark.parametrize("model", ["anthropic/claude-opus-5.5", "anthropic/claude-sonnet-5"])
def test_a_text_reply_stops_the_call_at_once_and_says_why(server_key, fake_llm, model):
    """Asking again would resend the text reply as the last turn: a prefill, which Opus 5.5
    rejects with a 400. Before the guard LangChain did exactly that, up to 10,007 times."""
    calls, set_reply = fake_llm
    set_reply(lambda kwargs: AIMessage(content="Score 4, fine.", usage_metadata=_usage(100),
                                       response_metadata={"finish_reason": "stop"}))
    spent: list[dict] = []
    with pytest.raises(provider.NoStructuredAnswer,
                       match=r"answered without calling the tool \(finish_reason=stop"):
        provider.run_structured_agent("grade", response_format=Verdict, model=model,
                                      on_usage=spent.append)
    assert len(calls) == 1
    assert spent and spent[0]["input_tokens"] == 100  # the failed attempt was paid for


def test_a_tool_call_cut_off_at_the_output_cap_stops_the_call_and_says_so(server_key, fake_llm):
    calls, set_reply = fake_llm
    set_reply(lambda kwargs: AIMessage(
        content="", response_metadata={"finish_reason": "length"},
        invalid_tool_calls=[{"name": kwargs["tools"][0]["function"]["name"],
                             "args": '{"score": 4, "rea', "id": "call_1", "error": None,
                             "type": "invalid_tool_call"}],
    ))
    with pytest.raises(provider.NoStructuredAnswer,
                       match=r"cut off at LLM_MAX_OUTPUT_TOKENS \(finish_reason=length"):
        provider.run_structured_agent("grade", response_format=Verdict, model="openai/gpt-6-luna")
    assert len(calls) == 1


def test_schema_errors_are_retried_with_the_error_and_capped(server_key, fake_llm):
    """A tool call whose arguments fail the schema is answered with a ToolMessage naming the
    error: that retry is a valid request, and it is the only one kept."""
    calls, set_reply = fake_llm
    set_reply(lambda kwargs: _tool_call(kwargs, {"score": "high"}, f"call_{len(calls)}"))
    with pytest.raises(provider.NoStructuredAnswer, match=r"fits the schema in 3 attempts"):
        provider.run_structured_agent("grade", response_format=Verdict, model="openai/gpt-6-luna")
    assert len(calls) == 3
    for call in calls:
        _assert_valid_request(call["messages"])


def test_a_schema_error_then_a_good_answer_returns_it(server_key, fake_llm):
    calls, set_reply = fake_llm
    set_reply(lambda kwargs: _tool_call(
        kwargs, {"score": "high"} if len(calls) == 1 else {"score": 4, "reason": "fine"}))
    spent: list[dict] = []
    out = provider.run_structured_agent("grade", response_format=Verdict, model="openai/gpt-6-luna",
                                        on_usage=spent.append)
    assert out == Verdict(score=4, reason="fine")
    assert len(calls) == 2
    assert spent == [{**_usage(200), "output_tokens": 20, "total_tokens": 220,
                      "model": "openai/gpt-6-luna"}]


@pytest.fixture
def judge_thread(monkeypatch):
    """A chained (sequential) judge column: one durable thread, kept in memory."""
    from langgraph.checkpoint.memory import InMemorySaver

    saver = InMemorySaver()
    monkeypatch.setattr(provider, "_checkpointer_for", lambda chat_id: saver if chat_id else None)
    return saver


def test_a_failed_item_leaves_the_judge_thread_as_it_was(server_key, fake_llm, judge_thread):
    """Items 1 and 3 answer, item 2 is cut off. Item 3 must go out after item 1's question and
    answer only: item 2's unanswered question and tool call would make the request a 400 and
    would reach every later item of the column."""
    calls, set_reply = fake_llm
    good = lambda kwargs: _tool_call(kwargs, {"score": 4, "reason": "fine"}, f"call_{len(calls)}")  # noqa: E731
    run = lambda item: provider.run_structured_agent(  # noqa: E731
        item, response_format=Verdict, model="openai/gpt-6-luna", chat_id="column-1")

    set_reply(good)
    run("item 1")
    set_reply(lambda kwargs: AIMessage(content='{"score": 4', response_metadata={"finish_reason": "length"}))
    with pytest.raises(provider.NoStructuredAnswer):
        run("item 2")
    set_reply(good)
    run("item 3")

    assert len(calls) == 3  # nothing of item 2 was resumed or retried
    sent = calls[-1]["messages"]
    _assert_valid_request(sent)
    assert [m.content for m in sent if isinstance(m, HumanMessage)] == ["item 1", "item 3"]


def test_a_chained_call_reports_only_its_own_usage(server_key, fake_llm, judge_thread):
    """With a checkpointer the agent returns the whole thread. Summing it billed item 1 again on
    item 2, item 1 and 2 again on item 3: about N²/2 calls recorded for N."""
    calls, set_reply = fake_llm
    set_reply(lambda kwargs: _tool_call(kwargs, {"score": 4, "reason": "fine"}, f"call_{len(calls)}"))
    spent: list[dict] = []
    for item in ("item 1", "item 2", "item 3"):
        provider.run_structured_agent(item, response_format=Verdict, model="openai/gpt-6-luna",
                                      chat_id="column-1", on_usage=spent.append)
    assert [u["input_tokens"] for u in spent] == [100, 100, 100]


def test_failure_analysis_stops_on_a_cut_off_answer(server_key, fake_llm):
    """Cluster analysis built its own agent and had no guard: a summary longer than the output
    cap was asked again and again, about 10,000 paid calls before LangGraph gave up."""
    from tracely.infrastructure.llm import analysis_agents

    calls, set_reply = fake_llm
    set_reply(lambda kwargs: AIMessage(content='{"title": "x', response_metadata={"finish_reason": "length"}))
    with pytest.raises(provider.NoStructuredAnswer, match="cut off"):
        analysis_agents.analyze_cluster("trace 1: ...")
    assert len(calls) == 1
    with pytest.raises(provider.NoStructuredAnswer, match="cut off"):  # and the call that merges clusters
        analysis_agents.consolidate([{"index": 0, "title": "t", "description": "d"}])
    assert len(calls) == 2


@pytest.mark.parametrize("model", [
    "anthropic/claude-opus-5.5", "anthropic/claude-sonnet-5.5", "anthropic/claude-fable-5.1",
    "anthropic/claude-opus-5", "anthropic/claude-opus-4.8", "anthropic/claude-sonnet-5",
    "anthropic/claude-haiku-5.5",
])
def test_no_temperature_is_sent_to_models_that_reject_it(server_key, model):
    assert provider.get_chat_model(model, temperature=0.0).temperature is None


@pytest.mark.parametrize("model", [
    "anthropic/claude-haiku-4.5", "anthropic/claude-sonnet-4.6", "anthropic/claude-opus-4.6",
    "openai/gpt-6-luna", "qwen/qwen3-32b",
])
def test_temperature_is_still_sent_where_the_model_takes_it(server_key, model):
    assert provider.get_chat_model(model, temperature=0.0).temperature == 0.0


def _completion() -> httpx.Response:
    return httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    })


def _transport(monkeypatch, handler) -> None:
    monkeypatch.setattr(provider, "_http_client", httpx.Client(transport=httpx.MockTransport(handler)))


def test_run_chat_omits_temperature_for_models_that_reject_it(server_key, monkeypatch):
    sent: list[dict] = []

    def fake_post(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return _completion()

    _transport(monkeypatch, fake_post)
    provider.run_chat([{"role": "user", "content": "hi"}], model="anthropic/claude-opus-5.5", temperature=1.0)
    provider.run_chat([{"role": "user", "content": "hi"}], model="anthropic/claude-haiku-4.5", temperature=0.3)
    assert "temperature" not in sent[0]
    assert sent[1]["temperature"] == 0.3


def test_run_chat_logs_a_temperature_it_does_not_send(server_key, monkeypatch):
    """A target temperature of 0.0 on Opus 5.5 is stored on the audit but cannot be sent."""
    from structlog.testing import capture_logs

    _transport(monkeypatch, lambda request: _completion())
    with capture_logs() as logs:
        provider.run_chat([{"role": "user", "content": "hi"}], model="anthropic/claude-opus-5.5", temperature=0.0)
        provider.run_chat([{"role": "user", "content": "hi"}], model="anthropic/claude-opus-5.5", temperature=1.0)
    dropped = [e for e in logs if e["event"] == "temperature_not_sent"]
    assert [e["temperature"] for e in dropped] == [0.0]


def test_posthog_capture_never_carries_prompts_or_outputs(monkeypatch):
    """Judge, realism and evaluator calls carry whole transcripts and customers' traces. AI
    Observability keeps the usage metadata; the content stays out unless someone turns it on."""
    pytest.importorskip("posthog")

    class _Client:
        privacy_mode = False

    monkeypatch.setattr(provider, "_posthog", lambda: _Client())
    [handler] = provider._posthog_callbacks("session", "user")
    assert handler._privacy_mode is True
