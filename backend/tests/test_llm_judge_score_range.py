"""A judge score outside the 0..1 scale its threshold is set on is refused, never clipped.

Clipping turned a scale mismatch into a verdict: a model answering 3 on a rubric that says 1-10
became 1.0 and PASSED. The provider is stubbed; nothing reaches a network.
"""

from __future__ import annotations

import json

import pytest

from tracely.config import settings
from tracely.domain.evaluation.evaluators.base import RUN
from tracely.domain.evaluation.evaluators.llm_judge import LLMJudgeEvaluator
from tracely.domain.evaluation.results import RunContext
from tracely.domain.evaluation.verdict import rollup_verdict
from tracely.domain.traces.spans import root_span
from tracely.infrastructure.llm import provider

_SPAN = {
    "span_id": "s1", "parent_span_id": "", "type": "GENERATION", "name": "llm",
    "level": "DEFAULT", "status_message": "", "start_time": None, "end_time": None,
    "agent_id": "agent", "agent_run_id": "run-1", "turn_id": "", "step_id": "",
    "model_id": "m", "input": "hi", "output": "hello", "tool_call_names": [],
    "trace_id": "t1", "is_app_root": 1, "conversation_id": "",
}


@pytest.fixture(autouse=True)
def judge_key(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", "test-key")


def _run(monkeypatch, config: dict, **fields):
    monkeypatch.setattr(
        provider, "run_structured_agent",
        lambda prompt, *, response_format, **_: response_format(**fields),
    )
    monkeypatch.setattr(
        provider, "run_text_agent", lambda prompt, **_: json.dumps(fields),
    )
    ev = LLMJudgeEvaluator()
    ev.level, ev.score_name = RUN, "probe"
    return ev.run(RunContext("p", "t1", "run-1", [_SPAN], root_span([_SPAN])), config)[0]


def test_a_score_on_another_scale_is_not_graded_instead_of_clipped_to_pass(monkeypatch):
    r = _run(monkeypatch, {"prompt": "Rate 1 to 10.", "threshold": 0.6}, score=3, reason="poor")
    assert r.verdict == "ERROR" and r.error and "outside 0..1" in r.comment


def test_a_score_on_the_scale_still_grades(monkeypatch):
    r = _run(monkeypatch, {"prompt": "Grade.", "threshold": 0.6}, score=1.0, reason="good")
    assert (r.verdict, r.value) == ("PASS", 1.0)


def test_a_json_score_on_another_scale_gated_by_a_threshold_is_not_graded(monkeypatch):
    r = _run(monkeypatch, {"output_type": "json", "threshold": 0.6}, score=4, reason="1-5 scale")
    assert r.verdict == "ERROR" and r.error


def test_a_json_score_on_another_scale_with_no_threshold_stays_informational(monkeypatch):
    r = _run(monkeypatch, {"output_type": "json"}, score=4, reason="1-5 scale")
    assert r.verdict == "" and r.value is None and not r.error
    assert json.loads(r.string_value)["score"] == 4  # the user's own field, as they defined it


_ENUM_SCORE = {  # what the schema builder saves for an Enum field named `score`
    "type": "object", "required": ["score"],
    "properties": {"score": {"type": "string", "enum": ["0", "0.5", "1"]}, "reason": {"type": "string"}},
}


@pytest.mark.parametrize("schema", [None, _ENUM_SCORE], ids=["free-form", "enum"])
@pytest.mark.parametrize("score,verdict", [("0", "FAIL"), ("0.5", "FAIL"), ("1", "PASS")])
def test_a_json_score_that_arrives_as_a_string_is_gated(monkeypatch, schema, score, verdict):
    config = {"output_type": "json", "threshold": 0.6, "output_schema": schema}
    r = _run(monkeypatch, config, score=score, reason="r")
    assert (r.verdict, r.value) == (verdict, float(score))
    assert json.loads(r.string_value)["score"] == score  # shown as the judge returned it
    assert rollup_verdict([{"name": "probe", "verdict": r.verdict}], advisory=[]) == verdict


def test_a_json_score_string_on_another_scale_is_not_graded(monkeypatch):
    r = _run(monkeypatch, {"output_type": "json", "threshold": 0.6}, score="4", reason="1-5 scale")
    assert r.verdict == "ERROR" and r.error


@pytest.mark.parametrize("score", ["good", "", "4/5", True, None])
def test_a_json_score_that_is_not_a_number_stays_informational(monkeypatch, score):
    r = _run(monkeypatch, {"output_type": "json", "threshold": 0.6}, score=score, reason="r")
    assert (r.verdict, r.value, r.error) == ("", None, False)


@pytest.mark.parametrize("config", [
    {"prompt": "Rate 1-10.", "threshold": 0.6},
    {"prompt": "Rate 1-10.", "threshold": 0.6, "output_type": "json"},  # free-form JSON
    {"prompt": "Rate 1-10.", "threshold": 0.6, "output_type": "json", "output_schema": {
        "type": "object", "properties": {"score": {"type": "number"}, "reason": {"type": "string"}},
    }},
])
def test_a_refused_score_keeps_the_usage_of_the_call_that_was_paid_for(monkeypatch, config):
    paid = {"input_tokens": 1000, "output_tokens": 50, "model": "judge-x"}

    def billed(prompt, *, response_format, on_usage=None, **_):
        on_usage(paid)
        return response_format(score=3, reason="poor")

    def billed_text(prompt, *, on_usage=None, **_):
        on_usage(paid)
        return json.dumps({"score": 3, "reason": "poor"})

    monkeypatch.setattr(provider, "run_structured_agent", billed)
    monkeypatch.setattr(provider, "run_text_agent", billed_text)
    ev = LLMJudgeEvaluator()
    ev.level, ev.score_name = RUN, "probe"
    r = ev.run(RunContext("p", "t1", "run-1", [_SPAN], root_span([_SPAN])), config)[0]
    assert r.error and "judge-x" in r.comment
    assert r.usage == {"input_tokens": 1000, "output_tokens": 50, "model": "judge-x"}
