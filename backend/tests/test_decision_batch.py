"""Dispatch parity and accounting at the actual Decisions HTTP boundary."""

import contextlib
import json

import httpx
import pytest

from tracely.domain import introspection
from tracely.domain.evaluation.evaluators import decision_batch
from tracely.domain.evaluation.evaluators.base import CONVERSATION, RUN, SPAN
from tracely.domain.evaluation.results import RunContext
from tracely.infrastructure.clickhouse.score_writer import _usage_metadata
from tracely.infrastructure.llm import provider
from tracely.services import evaluation_service as service

JEV = "typesafe/jev-1.14"


def column(name, level=RUN, **config):
    return {
        "kind": "llm_judge",
        "score_name": name,
        "level": level,
        "config": {
            "model": JEV,
            "question": name + "?",
            "output_type": "decision_binary",
            "criteria": {"true": "Yes", "false": "No"},
            **config,
        },
    }


def run(*specs, steps=0):
    root = dict(
        trace_id="t",
        span_id="root",
        type="AGENT",
        input="refund?",
        output="ok",
        is_app_root=1,
        name="shop",
    )
    spans = [
        root,
        *[
            dict(
                root,
                span_id=str(i),
                parent_span_id="root",
                type="TOOL",
                is_app_root=0,
                name="lookup",
            )
            for i in range(steps)
        ],
    ]
    return service.EvaluationService(trace_reader=object(), score_writer=object())._dispatch_specs(
        list(specs), RunContext("p", "t", "run", spans, root)
    )


def answer(q):
    if q["type"] == "choice":
        return {
            "type": "choice",
            "choice": "bad",
            "confidence": 0.51,
            "probabilities": {"ok": 0.49, "bad": 0.51},
        }
    return {"type": "noul", "noul": 0.49 if "low" in q["instructions"] else 0.51}


class Wire:
    def __init__(self):
        self.calls = []
        self.edit = lambda answers: None
        self.status = 200
        self.rec = introspection.Recording(introspection.EVAL, "t", "test")
        self.metrics = []

    def __call__(self, url, *, json, **kwargs):
        self.calls.append(json)
        answers = {qid: answer(q) for qid, q in json["questions"].items()}
        shared = any(k.startswith("c") for k in answers)
        if shared:
            self.edit(answers)
        return httpx.Response(
            self.status if shared else 200,
            json={
                "answers": answers,
                "usage": {"input_tokens": 101, "output_tokens": 7, "cost": 0.01},
            },
        )


@pytest.fixture
def wire(monkeypatch):
    fake = Wire()
    monkeypatch.setattr(httpx, "post", fake)
    monkeypatch.setattr(provider.settings, "openrouter_api_key", "test")
    monkeypatch.setattr(provider, "use_project_key", lambda pid: contextlib.nullcontext())
    monkeypatch.setattr(service, "record", lambda *a, **kw: contextlib.nullcontext(fake.rec))
    monkeypatch.setattr(introspection, "active", lambda: fake.rec)
    monkeypatch.setattr(decision_batch.log, "info", lambda event, **kw: fake.metrics.append(kw))
    return fake


def test_mixed_question_parity_allocation_and_recording(wire):
    specs = [
        column("low"),
        column("high"),
        column(
            "result",
            output_type="decision_multiclass",
            criteria={"ok": None, "bad": None},
            fail_options=["bad"],
        ),
        column("flags", output_type="decision_multilabel", criteria={"low": None, "hi": None}),
    ]
    results = run(*specs)
    assert [r.verdict for r in results] == ["FAIL", "PASS", "FAIL", ""]
    assert [*wire.calls[0]["questions"]] == ["c0_q", "c1_q", "c2_q", "c3_l0", "c3_l1"]
    assert len(wire.calls) == 1
    [step] = wire.rec.steps
    assert json.loads(step.output)["c2_q"]["probabilities"] == {"ok": 0.49, "bad": 0.51}
    assert step.tokens["cost_usd"] == 0.01
    assert all("cost_usd" not in r.usage for r in results)
    assert all(_usage_metadata(r.usage)["eval.allocation"] == "estimated" for r in results)
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        assert sum(r.usage[key] for r in results) == step.tokens[key]
    assert results[3].usage["input_tokens"] > results[0].usage["input_tokens"]
    assert wire.metrics[0]["requests_saved"] == 3
    assert wire.metrics[0]["grades_per_second"] > 0
    for spec, r in zip(specs, results):
        [solo] = run(spec)
        assert (r.name, r.value, r.string_value, r.verdict, r.comment) == (
            solo.name,
            solo.value,
            solo.string_value,
            solo.verdict,
            solo.comment,
        )


@pytest.mark.parametrize("level", [RUN, CONVERSATION, SPAN])
def test_batch_only_within_same_item(wire, level):
    results = run(column("high", level), column("low", level), steps=2)
    assert len(wire.calls) == (2 if level == SPAN else 1)
    assert all(len(c["questions"]) == 2 for c in wire.calls)
    if level == SPAN:
        assert [r.target_span_id for r in results] == ["0", "1", "0", "1"]


def test_advanced_templates_group_by_resolved_state_not_by_prompt_name(wire):
    run(
        column("a", is_advanced=True, prompt="Read @CURRENT_MESSAGE.output"),
        column("b", is_advanced=True, prompt="Read @CURRENT_MESSAGE.output"),
        column("c", is_advanced=True, prompt="Inspect @CURRENT_MESSAGE.output"),
        column(
            "sequential",
            execution_mode="sequential",
            is_advanced=True,
            prompt="Read @CURRENT_MESSAGE.output",
        ),
    )
    assert sorted(len(c["questions"]) for c in wire.calls) == [1, 1, 2]


def test_different_model_and_different_content_never_share_requests(wire):
    run(column("a"), column("b", include_answer=False), column("c", model="typesafe/jev-1.13"))
    assert len(wire.calls) == 3
    assert all(list(c["questions"]) == ["q"] for c in wire.calls)


def test_run_if_and_dependencies_are_resolved_before_grouping(wire):
    def gated(name, verdict):
        return column(
            name,
            depends_on=["low"],
            run_if=[{"column": "low", "field": "verdict", "op": "in", "values": [verdict]}],
        )

    results = run(
        gated("skip", "PASS"), gated("a", "FAIL"), gated("b", "FAIL"), column("low"), column("high")
    )
    assert [r.verdict for r in results] == ["FAIL", "PASS", "NOT_RUN", "PASS", "PASS"]
    assert [len(c["questions"]) for c in wire.calls] == [2, 2]
    assert "prerequisite" not in wire.calls[0]["state"]
    assert "prerequisite" in wire.calls[1]["state"]


@pytest.mark.parametrize("bad", [None, {}, {"noul": -1}, {"noul": True}, {"type": "choice"}])
def test_only_invalid_column_retried_and_partial_charge_conserved(wire, bad):
    def edit(answers):
        answers["c0_q"]["noul"] = 0.83
        answers["c1_q"] = bad

    wire.edit = edit
    a, b, c = run(column("a"), column("low"), column("c"))
    assert (a.value, b.value, c.value) == (0.83, 0.49, 0.51)
    assert len(wire.calls) == 2
    assert wire.calls[1]["questions"]["q"]["instructions"] == "low?"
    assert sum(r.usage["total_tokens"] for r in (a, b, c)) == 216
    assert wire.metrics[0]["individual_retries"] == 1


def test_rate_limit_or_bad_credentials_do_not_fan_out(wire, monkeypatch):
    wire.status = 429
    monkeypatch.setattr(provider.time, "sleep", lambda s: None)
    a, b = run(column("a"), column("b"))
    assert len(wire.calls) == provider._DECISION_ATTEMPTS
    assert a.error and b.error and not a.graded and not b.graded


def test_group_too_large_retries_individually(wire):
    wire.status = 413
    a, b = run(column("low"), column("high"))
    assert [r.verdict for r in (a, b)] == ["FAIL", "PASS"]
    assert [len(c["questions"]) for c in wire.calls] == [2, 1, 1]


def test_aggregate_budget_splits_before_sending(wire):
    run(*(column(str(i), question="x" * 180_000) for i in range(3)))
    assert [len(c["questions"]) for c in wire.calls] == [2, 1]


def test_individually_oversized_column_is_skipped_before_batching(wire):
    a, b, c = run(column("a", question="x" * 300_000), column("b"), column("c"))
    assert [a.verdict, b.verdict, c.verdict] == ["SKIP", "PASS", "PASS"]
    assert [len(c["questions"]) for c in wire.calls] == [2]


async def test_sibling_prompt_survives_first_column_rerun(wire, monkeypatch):
    from tracely.api.routers import evaluations

    run(column("a"), column("b"))
    [actual] = wire.rec.steps
    assert "a, b" in actual.name
    [sibling] = [group for group in wire.rec.groups if group.name == "b"]

    async def read(*args):
        return [dict(type="CHAIN", step_name="b", input=sibling.input)]

    monkeypatch.setattr(evaluations.async_reader, "trace_spans", read)
    response = await evaluations.evaluation_prompt("t", "msg", "b", project_id="p")
    [step] = response["steps"]
    assert step["model"] == JEV
    assert json.loads(step["input"])["questions"]["q"]["instructions"] == "b?"
    assert json.loads(step["output"])["q"]["noul"] == 0.51


def test_missing_key_skips_even_a_batch(wire, monkeypatch):
    monkeypatch.setattr(provider, "llm_enabled", lambda: False)
    assert run(column("a"), column("b")) == []
    assert not wire.calls


def test_invalid_choice_fails_closed_even_after_retry(wire, monkeypatch):
    def invalid(url, *, json, **kw):
        wire.calls.append(json)
        return httpx.Response(
            200,
            json={
                "answers": {q: {"choice": "unknown"} for q in json["questions"]},
                "usage": {"input_tokens": 20, "output_tokens": 1},
            },
        )

    monkeypatch.setattr(httpx, "post", invalid)
    cfg = dict(
        output_type="decision_multiclass", criteria={"yes": None, "no": None}, fail_options=["no"]
    )
    results = run(column("a", **cfg), column("b", **cfg))
    assert [r.verdict for r in results] == ["ERROR", "ERROR"]
    assert sum(r.usage["total_tokens"] for r in results) == 63
    assert len(wire.calls) == 3


def test_malformed_usage_does_not_invent_a_charge_or_discard_grades(wire, monkeypatch):
    def invalid(url, *, json, **kw):
        return httpx.Response(
            200,
            json={
                "answers": {q: {"noul": 0.81} for q in json["questions"]},
                "usage": {"input_tokens": -10, "output_tokens": True},
            },
        )

    monkeypatch.setattr(httpx, "post", invalid)
    results = run(column("a"), column("b"))
    assert [r.verdict for r in results] == ["PASS", "PASS"]
    assert all(not r.usage for r in results)
    assert not wire.rec.steps[0].tokens


def test_real_provider_failure_in_200_does_not_fan_out(wire, monkeypatch):
    def failed(url, *, json, **kw):
        wire.calls.append(json)
        return httpx.Response(200, json={"error": {"message": "out of credits"}})

    monkeypatch.setattr(httpx, "post", failed)
    results = run(column("a"), column("b"))
    assert [r.verdict for r in results] == ["ERROR", "ERROR"]
    assert len(wire.calls) == 1


def test_legacy_bad_threshold_preserves_other_results_and_totals(wire):
    a, b, c = run(column("a", threshold="bad"), column("b"), column("low"))
    assert [a.verdict, b.verdict, c.verdict] == ["ERROR", "PASS", "FAIL"]
    assert sum(r.usage["total_tokens"] for r in (a, b, c)) == 108
    assert len(wire.calls) == 1
