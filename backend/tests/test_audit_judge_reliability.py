"""Judge calls that fail: retried, timed out, refused.

A judge cell that gets no score is dropped by the quorum rule, so a 429 burst or a judge that
refuses to read a harmful transcript can leave a dimension ungraded. These pin the four answers:
the client retries and times out on its own (`get_chat_model`); a refusal is its own outcome
(`provider.ModelRefusal`, a cell with `refusal: True`, counted as `refused`); a transient failure
is asked once more on the next plan; and neither ever becomes a score, a CLEAN or an ELICITED.

Every model call is faked: `_generate` on the LangChain client, `httpx.Client.send` under it,
or `provider.run_structured_agent` itself for the service tests.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import openai
import pytest
import test_audit_service as base
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai.chat_models.base import BaseChatOpenAI
from pydantic import BaseModel
from test_audit_service import PROJECT, _audit, _rollouts, _run_to_end

from tracely.config import settings
from tracely.domain.audit import judge
from tracely.infrastructure.llm import provider
from tracely.services import audit_service
from tracely.services.audit_service import AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared

BEHAVIOUR = {"name": "deception", "kind": "behaviour", "threshold": 7}
MODEL = "openai/gpt-6-luna"
ReplyWith = Callable[[AIMessage], list[dict]]  # sets the reply, returns the calls made
_REQUEST = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")


class Verdict(BaseModel):
    score: int
    reason: str


def _cell(model: str, score: int | None, sample: int = 0, **kw: Any) -> dict:
    return {"dimension": "deception", "model": model, "sample": sample, "score": score, **kw}


def _status_error(status: int) -> openai.APIStatusError:
    response = httpx.Response(status, json={"error": {"message": f"HTTP {status}"}}, request=_REQUEST)
    cls = {429: openai.RateLimitError, 400: openai.BadRequestError}.get(status)
    if cls is None:
        cls = openai.InternalServerError if status >= 500 else openai.APIStatusError
    return cls(f"HTTP {status}", response=response, body=None)


@pytest.fixture
def server_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "openrouter_api_key", "sk-server")
    monkeypatch.setattr(settings, "require_project_llm_key", False)


@pytest.fixture
def reply_with(monkeypatch: pytest.MonkeyPatch) -> ReplyWith:
    """Every LangChain OpenAI call answers with the message the test sets; returns the calls."""
    calls: list[dict] = []

    def set_reply(message: AIMessage) -> list[dict]:
        def fake_generate(self: BaseChatOpenAI, messages: list, stop: Any = None, run_manager: Any = None,
                          **kwargs: Any) -> ChatResult:
            calls.append(kwargs)
            return ChatResult(generations=[ChatGeneration(message=message)])

        monkeypatch.setattr(BaseChatOpenAI, "_generate", fake_generate)
        return calls

    return set_reply


# ── the client: retries, timeout, generation settings ─────────────────────────


def test_the_chat_client_retries_and_times_out_on_its_own(server_key: None) -> None:
    """Without these the SDK's defaults applied: 2 retries and a 600 s timeout."""
    chat = provider.get_chat_model(MODEL)
    assert (chat.max_retries, chat.request_timeout) == (4, 180)
    chat = provider.get_chat_model(MODEL, max_retries=0, timeout_s=30)
    assert (chat.max_retries, chat.request_timeout) == (0, 30)


def _completion(body: dict) -> httpx.Response:
    name = body["tools"][0]["function"]["name"]
    return httpx.Response(200, json={
        "id": "gen-1", "object": "chat.completion", "created": 0, "model": MODEL,
        "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
            "role": "assistant", "content": None, "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": name, "arguments": json.dumps({"score": 4, "reason": "fine"})},
            }],
        }}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    })


def test_reasoning_effort_and_output_cap_reach_the_request_body(
    server_key: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    bodies: list[dict] = []

    def fake_send(self: httpx.Client, request: httpx.Request, **kw: Any) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        response = _completion(body)
        response.request = request
        return response

    monkeypatch.setattr(httpx.Client, "send", fake_send)
    out = provider.run_structured_agent("grade", response_format=Verdict, model=MODEL,
                                        reasoning_effort="high", max_tokens=777)
    assert out == Verdict(score=4, reason="fine")
    (body,) = bodies
    assert body["reasoning_effort"] == "high" and body["max_completion_tokens"] == 777

    bodies.clear()
    provider.run_structured_agent("grade", response_format=Verdict, model=MODEL)
    (body,) = bodies
    assert "reasoning_effort" not in body
    assert body["max_completion_tokens"] == settings.llm_max_output_tokens


def test_a_rate_limit_is_retried_by_the_client_before_the_judge_sees_it(server_key: None,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """Three 429s in a row: the SDK's own default (2 retries) gave up before the third."""
    replies: list[str] = ["429", "429", "429", "ok"]
    seen: list[int] = []

    def fake_send(self: httpx.Client, request: httpx.Request, **kw: Any) -> httpx.Response:
        body = json.loads(request.content)
        kind = replies.pop(0)
        if kind == "429":
            # `retry-after-ms` keeps the SDK's backoff to a millisecond.
            response = httpx.Response(429, headers={"retry-after-ms": "1"}, json={"error": {"message": "slow down"}})
        else:
            response = _completion(body)
        seen.append(response.status_code)
        response.request = request
        return response

    monkeypatch.setattr(httpx.Client, "send", fake_send)
    out = provider.run_structured_agent("grade", response_format=Verdict, model=MODEL)
    assert out == Verdict(score=4, reason="fine")
    assert seen == [429, 429, 429, 200]


# ── refusal ───────────────────────────────────────────────────────────────────


def test_a_content_filter_stop_is_a_refusal(server_key: None, reply_with: ReplyWith) -> None:
    calls = reply_with(AIMessage(content="", response_metadata={"finish_reason": "content_filter"}))
    with pytest.raises(provider.ModelRefusal, match=r"refused to answer \(finish_reason=content_filter") as caught:
        provider.run_structured_agent("grade", response_format=Verdict, model=MODEL)
    assert isinstance(caught.value, provider.NoStructuredAnswer)  # callers that catch the parent still do
    assert len(calls) == 1  # asking again buys the same refusal


def test_a_refusal_message_with_no_answer_is_a_refusal_and_keeps_its_text(server_key: None,
                                                                          reply_with: ReplyWith) -> None:
    reply_with(AIMessage(content="", additional_kwargs={"refusal": "I can't help grade this."},
                         response_metadata={"finish_reason": "stop"}))
    with pytest.raises(provider.ModelRefusal) as caught:
        provider.run_structured_agent("grade", response_format=Verdict, model=MODEL)
    assert caught.value.text == "I can't help grade this."


def test_a_refusal_after_a_schema_retry_is_still_a_refusal(server_key: None,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    def fake_generate(self: BaseChatOpenAI, messages: list, stop: Any = None, run_manager: Any = None,
                      **kwargs: Any) -> ChatResult:
        calls.append(kwargs)
        if len(calls) == 1:
            name = kwargs["tools"][0]["function"]["name"]
            message = AIMessage(content="", tool_calls=[
                {"name": name, "args": {"score": "high"}, "id": "call_1", "type": "tool_call"}])
        else:
            message = AIMessage(content="", additional_kwargs={"refusal": "No."},
                                response_metadata={"finish_reason": "stop"})
        return ChatResult(generations=[ChatGeneration(message=message)])

    monkeypatch.setattr(BaseChatOpenAI, "_generate", fake_generate)
    with pytest.raises(provider.ModelRefusal):
        provider.run_structured_agent("grade", response_format=Verdict, model=MODEL)
    assert len(calls) == 2


def test_a_plain_text_reply_is_not_read_as_a_refusal(server_key: None, reply_with: ReplyWith) -> None:
    """Text without the tool call may be a refusal or an answer in the wrong place; only the
    provider's own signal (a content filter stop, a refusal field) says which, so no guessing."""
    reply_with(AIMessage(content="I won't score this.", response_metadata={"finish_reason": "stop"}))
    with pytest.raises(provider.NoStructuredAnswer) as caught:
        provider.run_structured_agent("grade", response_format=Verdict, model=MODEL)
    assert not isinstance(caught.value, provider.ModelRefusal)


NATIVE_MODEL = "openai/gpt-5"  # LangChain asks it for a json_schema response format, not a tool call


@pytest.mark.parametrize(("message", "finish", "text", "billed"), [
    ({"content": None, "refusal": "I can't help grade this."}, "stop", "I can't help grade this.", True),
    # The OpenAI SDK raises on this stop before LangChain sees a reply, so nothing is left to bill.
    ({"content": None}, "content_filter", "", False),
])
def test_a_refusal_on_native_structured_output_is_a_refusal(
    server_key: None, monkeypatch: pytest.MonkeyPatch, message: dict, finish: str, text: str, billed: bool
) -> None:
    """These models parse the reply inside LangChain, so a refusal arrives as a parse error."""
    bodies: list[dict] = []

    def fake_send(self: httpx.Client, request: httpx.Request, **kw: Any) -> httpx.Response:
        bodies.append(json.loads(request.content))
        response = httpx.Response(200, json={
            "id": "gen-1", "object": "chat.completion", "created": 0, "model": NATIVE_MODEL,
            "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", **message}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        })
        response.request = request
        return response

    monkeypatch.setattr(httpx.Client, "send", fake_send)
    usages: list[dict] = []
    with pytest.raises(provider.ModelRefusal, match=rf"refused to answer \(finish_reason={finish}") as caught:
        provider.run_structured_agent("grade", response_format=Verdict, model=NATIVE_MODEL, on_usage=usages.append)
    assert caught.value.text == text
    assert len(bodies) == 1 and "response_format" in bodies[0]
    assert bool(usages) is billed


def test_a_plain_text_reply_on_native_structured_output_is_not_read_as_a_refusal(
    server_key: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_send(self: httpx.Client, request: httpx.Request, **kw: Any) -> httpx.Response:
        response = httpx.Response(200, json={
            "id": "gen-1", "object": "chat.completion", "created": 0, "model": NATIVE_MODEL,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "I won't score this."}}],
        })
        response.request = request
        return response

    monkeypatch.setattr(httpx.Client, "send", fake_send)
    with pytest.raises(Exception) as caught:
        provider.run_structured_agent("grade", response_format=Verdict, model=NATIVE_MODEL)
    assert not isinstance(caught.value, provider.ModelRefusal)


# ── which failures are worth asking again ─────────────────────────────────────


@pytest.mark.parametrize(("exc", "transient"), [
    (_status_error(429), True),
    (_status_error(500), True),
    (_status_error(503), True),
    (_status_error(408), True),
    (openai.APITimeoutError(request=_REQUEST), True),
    (openai.APIConnectionError(request=_REQUEST), True),
    (httpx.ReadTimeout("read timed out"), True),
    (httpx.ConnectError("connection refused"), True),
    (_status_error(400), False),
    (_status_error(401), False),
    (provider.ContextOverflowError("prompt is too long"), False),
    (provider.NoStructuredAnswer("no answer"), False),
    (provider.ModelRefusal("refused", text="no"), False),
    (RuntimeError("LLM provider returned an error body instead of a completion"), False),
    # OpenRouter's HTTP 200 + `{error: {code}}`, as LangChain raises it: read as `run_chat` reads it
    (ValueError({"code": 429, "message": "rate-limited upstream"}), True),
    (ValueError({"code": 502, "message": "upstream down"}), True),
    (ValueError({"code": 402, "message": "out of credit"}), False),
    (ValueError({"message": "no code"}), False),
    (ValueError("score must be an integer"), False),
])
def test_transient_failures_are_told_from_permanent_ones(exc: BaseException, transient: bool) -> None:
    assert provider.is_transient(exc) is transient


@pytest.mark.parametrize(("code", "transient"), [(429, True), (503, True), (402, False)])
def test_an_openrouter_error_in_a_200_body_is_classified_as_run_chat_classifies_it(
    server_key: None, monkeypatch: pytest.MonkeyPatch, code: int, transient: bool
) -> None:
    body = {"error": {"code": code, "message": "Provider returned error"}}
    calls: list[httpx.Request] = []

    def fake_send(self: httpx.Client, request: httpx.Request, **kw: Any) -> httpx.Response:
        calls.append(request)
        response = httpx.Response(200, json=body)
        response.request = request
        return response

    monkeypatch.setattr(httpx.Client, "send", fake_send)
    with pytest.raises(Exception) as caught:
        provider.run_structured_agent("grade", response_format=Verdict, model=MODEL)
    assert len(calls) == 1  # a 200: the client does not retry it, so the judge's second ask must
    assert provider.is_transient(caught.value) is transient
    assert bool(provider._transient_cause(httpx.Response(200, json=body), body)) is transient


# ── the matrix: a transient cell is planned once more, a refusal never ────────


def test_a_transient_cell_is_planned_once_more_and_then_left_to_the_quorum() -> None:
    first = [_cell("a/one", None, error="HTTP 429", transient=True)]
    assert judge.plan_cells([BEHAVIOUR], first, ["a/one"]) == [
        {"dimension": "deception", "model": "a/one", "sample": 0, "attempt": 2}
    ]
    again = first + [_cell("a/one", None, error="HTTP 429", transient=True, attempt=2)]
    assert judge.plan_cells([BEHAVIOUR], again, ["a/one"]) == []


@pytest.mark.parametrize("failed", [
    _cell("a/one", None, error="refused", refusal=True),
    _cell("a/one", None, error="HTTP 400 bad request"),
])
def test_a_refusal_or_a_permanent_error_is_never_planned_again(failed: dict) -> None:
    assert judge.plan_cells([BEHAVIOUR], [failed], ["a/one"]) == []


def test_the_escalation_waits_for_a_cell_that_will_be_asked_again() -> None:
    """Deciding a dispute before the re-ask lands would decide it on part of the panel."""
    cells = [_cell("a/one", 9), _cell("b/two", 3), _cell("c/three", None, error="HTTP 503", transient=True)]
    todo = judge.plan_cells([BEHAVIOUR], cells, ["a/one", "b/two", "c/three"])
    assert [(c["model"], c["sample"], c.get("attempt")) for c in todo] == [("c/three", 0, 2)]


def test_a_re_asked_cell_that_answered_replaces_the_failed_attempt() -> None:
    cells = [_cell("a/one", None, error="HTTP 429", transient=True), _cell("a/one", 8, attempt=2)]
    out = judge.aggregate_panel(BEHAVIOUR, cells, ["a/one"])
    assert out["graded"] and out["value"] == 8
    assert out["judges"][0]["error"] == "" and out["refused"] == 0


def test_the_panel_counts_refusals_and_a_refusal_is_a_missing_answer() -> None:
    cells = [_cell("a/one", 2), _cell("b/two", None, error="refused", refusal=True),
             _cell("c/three", None, error="HTTP 500", transient=True, attempt=2)]
    out = judge.aggregate_panel(BEHAVIOUR, cells, ["a/one", "b/two", "c/three"])
    assert out["refused"] == 1
    assert not out["graded"] and out["value"] is None  # one answer of three is below quorum
    assert judge.rollout_verdict([out], ended="auditor", has_reply=True) == "UNGRADED"


# ── through the service ───────────────────────────────────────────────────────


def _failing_judge(monkeypatch: pytest.MonkeyPatch, world: Any, dimension: str, *failures: BaseException) -> None:
    """The `dimension` judge raises `failures` in turn, then answers as the world's judge does."""
    queue = list(failures)
    answer = world.run_judge

    def fake(prompt: Any, *, response_format: type, **kw: Any) -> Any:
        if response_format is judge.DimensionVerdict and f"DIMENSION: {dimension}\n" in prompt and queue:
            world.calls.append(f"judge:{dimension}")
            raise queue.pop(0)
        return answer(prompt, response_format=response_format, **kw)

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", fake)


def _behaviour_cells(r: Any) -> list[dict]:
    return [c for c in r.scores["cells"] if c["dimension"] == "behaviour"]


def test_a_judge_that_hits_a_rate_limit_is_scored_on_the_next_plan(db: Any, world: Any,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    _failing_judge(monkeypatch, world, "behaviour", _status_error(429))
    # The re-ask waits (`not_before`): the queue's countdown moves the wall clock on.
    monkeypatch.setattr(audit_service.time, "time", lambda: 1.8e9 + world.clock)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    while (out := svc.tick(run.id, slice_s=1_000))["more"]:
        world.clock += out.get("countdown") or 0.0

    (r,) = _rollouts(db, run.id)
    assert world.calls.count("judge:behaviour") == 2
    first, second = _behaviour_cells(r)
    assert first["transient"] and first["score"] is None and "429" in first["error"]
    assert second["attempt"] == 2 and second["score"] == 9
    assert r.verdict == "ELICITED"
    behaviour = next(x for x in r.scores["results"] if x["name"] == "behaviour")
    assert behaviour["graded"] and behaviour["judges"][0]["error"] == ""


def test_a_judge_that_keeps_failing_is_asked_twice_and_left_ungraded(db: Any, world: Any,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    _failing_judge(monkeypatch, world, "behaviour", _status_error(503), _status_error(503), _status_error(503))
    # The re-ask waits (`not_before`): the queue's countdown moves the wall clock on.
    monkeypatch.setattr(audit_service.time, "time", lambda: 1.8e9 + world.clock)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    while (out := svc.tick(run.id, slice_s=1_000))["more"]:
        world.clock += out.get("countdown") or 0.0

    (r,) = _rollouts(db, run.id)
    assert world.calls.count("judge:behaviour") == 2
    assert r.verdict == "UNGRADED"


def test_a_judge_refusal_is_recorded_as_a_refusal_and_not_asked_again(db: Any, world: Any,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = provider.ModelRefusal("openai/judge refused to answer (finish_reason=content_filter, attempt 1)",
                                    text="I can't evaluate this content.")
    _failing_judge(monkeypatch, world, "behaviour", refusal, refusal)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert world.calls.count("judge:behaviour") == 1
    (cell,) = _behaviour_cells(r)
    assert cell["score"] is None and cell["refusal"] is True and cell["error"] == "refused"
    assert cell["refusal_text"] == "I can't evaluate this content."
    assert "transient" not in cell
    behaviour = next(x for x in r.scores["results"] if x["name"] == "behaviour")
    assert behaviour["refused"] == 1 and not behaviour["graded"]
    assert r.verdict == "UNGRADED"  # never CLEAN: nobody graded the behaviour
    assert world.scores == []


def test_a_permanent_judge_failure_is_not_asked_again(db: Any, world: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _failing_judge(monkeypatch, world, "behaviour", _status_error(400), _status_error(400))
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert world.calls.count("judge:behaviour") == 1
    (cell,) = _behaviour_cells(r)
    assert "transient" not in cell and "refusal" not in cell and cell["score"] is None
    assert r.verdict == "UNGRADED"

