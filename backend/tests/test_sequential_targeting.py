"""A sequential column on a turn its sampling or targeting leaves out.

The settled-thread pass halts a sequential column on a turn it did not run, so a column that could
not grade (no key, it raised) resumes at that turn next pass. A turn the column was sampled or
targeted OUT of read the same way — and targeting is deterministic per turn, so every pass stopped
on the same turn and the turns after it were never graded.
"""

from __future__ import annotations

import contextlib
from typing import ClassVar

import tracely.services.evaluation_service as es
from tracely.domain.evaluation.evaluators.base import RUN, Evaluator, EvaluatorRegistry
from tracely.domain.evaluation.results import EvalResult
from tracely.domain.evaluation.targeting import _sample_bucket


class _Probe(Evaluator):
    kind: ClassVar[str] = "probe"
    graded: ClassVar[list[str]] = []

    def run(self, ctx, params):
        _Probe.graded.append(ctx.trace_id)
        return [EvalResult("", RUN, "PASS")]


def _span(tid: str, i: int, env: str) -> dict:
    return {
        "span_id": f"s{tid}", "parent_span_id": "", "trace_id": tid, "conversation_id": "C",
        "is_app_root": 1, "type": "AGENT", "input": "q", "output": "a", "agent_id": "",
        "env": env, "start_time": i, "internal_kind": "",
    }


class _Reader:
    client = None

    def __init__(self, tids: list[str], envs: dict[str, str]):
        self.tids, self.envs = tids, envs

    def thread_trace_ids(self, project_id, thread_id):
        return self.tids

    def read_spans(self, project_id, tid):
        return [_span(tid, self.tids.index(tid), self.envs.get(tid, "prod"))]

    def read_thread_spans(self, project_id, thread_id):
        return [self.read_spans(project_id, t)[0] for t in self.tids]


class _Writer:
    eval_score_id = staticmethod(lambda *a: "x")

    def write_eval_scores(self, *a, **k):
        pass

    def retract_eval_scores(self, *a, **k):
        return 0


def _run_three_settle_passes(monkeypatch, tids, spec, envs=None) -> dict:
    progress: dict = {}
    _Probe.graded = []
    monkeypatch.setattr(es, "SyncSessionLocal", lambda: contextlib.nullcontext(None))
    monkeypatch.setattr(es.repositories, "chain_progress_load", lambda s, p, th: dict(progress))
    monkeypatch.setattr(
        es.repositories, "chain_progress_set",
        lambda s, p, name, th, turns, payload: progress.__setitem__(
            name, {"turn_ids": list(turns), "last_payload": payload}
        ),
    )
    monkeypatch.setattr(es.repositories, "chain_progress_clear", lambda *a, **k: None)
    import tracely.infrastructure.llm.checkpointer as cp
    import tracely.infrastructure.queue.thread_lock as tl

    monkeypatch.setattr(cp, "reset_chat", lambda *a, **k: None)
    monkeypatch.setattr(tl, "thread_pass_lock", lambda p, th: contextlib.nullcontext())
    monkeypatch.setattr(es.EvaluationService, "_milestone_first_check", staticmethod(lambda *a: None))
    monkeypatch.setattr(
        es.EvaluationService, "load_enabled_evaluators", staticmethod(lambda p, ids=None: [spec])
    )
    reg = EvaluatorRegistry()
    reg.register(_Probe)
    svc = es.EvaluationService(
        trace_reader=_Reader(tids, envs or {}), score_writer=_Writer(), registry=reg
    )
    for _ in range(3):  # what evaluate_conversation_task runs as the thread settles
        svc.evaluate_thread("p1", "C", execution_mode="sequential")
    return progress


def _spec(**kw) -> dict:
    return {
        "kind": "probe", "score_name": "seq", "level": RUN, "sampling": 1.0,
        "target_agent": "", "target_env": "", "config": {"execution_mode": "sequential"}, **kw,
    }


def test_a_sampled_out_turn_does_not_stop_the_column(monkeypatch):
    sampling = 0.5
    kept = [t for t in (f"k{i}" for i in range(200)) if _sample_bucket(t, "seq") < sampling]
    dropped = [t for t in (f"d{i}" for i in range(200)) if _sample_bucket(t, "seq") >= sampling]
    tids = [kept[0], dropped[0], kept[1]]

    progress = _run_three_settle_passes(monkeypatch, tids, _spec(sampling=sampling))
    assert _Probe.graded == [kept[0], kept[1]]  # each kept turn once; the dropped one never
    assert progress["seq"]["turn_ids"] == tids


def test_a_turn_from_another_env_does_not_stop_the_column(monkeypatch):
    tids = ["t1", "t2", "t3"]
    progress = _run_three_settle_passes(
        monkeypatch, tids, _spec(target_env="prod"), envs={"t2": "staging"}
    )
    assert _Probe.graded == ["t1", "t3"]
    assert progress["seq"]["turn_ids"] == tids


def test_a_turn_the_column_failed_to_run_still_halts_it(monkeypatch):
    """The halt rule this narrows: a column that should have run and didn't resumes there."""
    original = _Probe.run

    def flaky(self, ctx, params):
        if ctx.trace_id == "t2":
            raise RuntimeError("provider down")
        return original(self, ctx, params)

    monkeypatch.setattr(_Probe, "run", flaky)
    progress = _run_three_settle_passes(monkeypatch, ["t1", "t2", "t3"], _spec())
    assert "t3" not in _Probe.graded
    assert progress["seq"]["turn_ids"] == ["t1"]
