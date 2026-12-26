"""Score drops between scenario gates: a run that passes can still be worse than the last one.

Pure-function cases for `domain.gate.score_drop`, plus the service path through
`GateService.grade_scenarios` on the same in-memory harness as `test_scenario_hardening`.
"""

from __future__ import annotations

import pytest

from tracely.config import settings
from tracely.domain.gate.score_drop import score_drops
from tracely.infrastructure.db import models, repositories

from tests.test_scenario_hardening import PROJECT, _Reader, _svc, db  # noqa: F401  (fixture)


def test_drop_past_threshold_is_reported():
    (d,) = score_drops({"s1": {"goal": [0.5]}}, {"s1": {"goal": [0.9]}}, 0.1)
    assert d.name == "goal" and round(d.delta, 2) == -0.4 and d.scenarios == 1
    assert "goal -0.40 vs last green gate (0.90→0.50, 1 scenario)" == d.message()


def test_small_drop_and_improvement_are_not():
    assert score_drops({"s1": {"g": [0.85]}}, {"s1": {"g": [0.9]}}, 0.1) == []
    assert score_drops({"s1": {"g": [1.0]}}, {"s1": {"g": [0.2]}}, 0.1) == []


def test_zero_threshold_reports_any_decrease_but_not_an_unchanged_mean():
    """`--max-score-drop 0` is "no decrease allowed": `0 >= 0 - eps` used to list an evaluator
    whose mean did not move, and the gate failed on unchanged scores."""
    assert score_drops({"s1": {"g": [0.9]}}, {"s1": {"g": [0.9]}}, 0.0) == []
    assert score_drops({"s1": {"g": [0.7, 0.9]}}, {"s1": {"g": [0.8, 0.8]}}, 0.0) == []
    (d,) = score_drops({"s1": {"g": [0.89]}}, {"s1": {"g": [0.9]}}, 0.0)
    assert round(d.delta, 2) == -0.01


def test_only_shared_scenarios_are_compared():
    # s2 only ran this time with a low score: a different subset is not a regression.
    cur = {"s1": {"g": [0.9]}, "s2": {"g": [0.1]}}
    assert score_drops(cur, {"s1": {"g": [0.9]}}, 0.1) == []


def test_non_unit_scale_and_excluded_names_are_skipped():
    cur = {"s1": {"latency": [900.0], "adv": [0.0]}}
    base = {"s1": {"latency": [100.0], "adv": [1.0]}}
    assert score_drops(cur, base, 0.1, exclude=["adv"]) == []


def _gate(db, gid, status, trace_ids, created):  # noqa: F811
    db.add(models.GateRun(
        id=gid, project_id=PROJECT, agent_id="a1", env="ci", status=status,
        passed=0, failed=0, skipped=0, total=1, created_at=created,
    ))
    db.add(models.GateCase(
        id=f"gc-{gid}", gate_run_id=gid, scenario_id="sc1", candidate_trace_id=f"c-{gid}",
        verdict="PASS" if status == "PASS" else "PENDING", detail={"trace_ids": trace_ids},
    ))
    db.commit()


def _run(db, monkeypatch, max_score_drop, old=0.9, new=0.6):  # noqa: F811
    from datetime import datetime, timedelta, timezone

    monkeypatch.setattr(settings, "gate_scenario_span_grace_s", 0)
    db.add(models.Scenario(id="sc1", project_id=PROJECT, agent_id="a1", title="s", kind="SCRIPTED", turns=[]))
    now = datetime.now(timezone.utc)
    _gate(db, "old", "PASS", ["t-old"], now - timedelta(days=1))
    _gate(db, "new", "RUNNING", ["t-new"], now)
    reader = _Reader(scores={
        "t-old": [{"name": "goal", "verdict": "PASS", "value": old}],
        "t-new": [{"name": "goal", "verdict": "PASS", "value": new}],
    })
    return _svc(db, reader=reader).grade_scenarios("new", max_score_drop=max_score_drop)


def test_passing_gate_with_a_score_drop_warns(db, monkeypatch):  # noqa: F811
    gate = _run(db, monkeypatch, None)
    assert gate.status == "PASS"
    assert any(w.startswith("score drop: goal -0.30") for w in gate.warnings)


def test_max_score_drop_makes_it_block(db, monkeypatch):  # noqa: F811
    gate = _run(db, monkeypatch, 0.2)
    assert gate.status == "FAIL"


def test_drop_below_max_score_drop_still_passes(db, monkeypatch):  # noqa: F811
    gate = _run(db, monkeypatch, 0.5)
    assert gate.status == "PASS" and gate.warnings


def test_a_conversation_level_score_drop_is_reported(db, monkeypatch):  # noqa: F811
    """CONVERSATION-level scores sit on the thread (`candidate_trace_id`), not on a turn's
    trace, so a drop in a conversation evaluator used to be invisible here."""
    from datetime import datetime, timedelta, timezone

    monkeypatch.setattr(settings, "gate_scenario_span_grace_s", 0)
    db.add(models.Scenario(id="sc1", project_id=PROJECT, agent_id="a1", title="s", kind="SCRIPTED", turns=[]))
    now = datetime.now(timezone.utc)
    _gate(db, "old", "PASS", ["t-old"], now - timedelta(days=1))
    _gate(db, "new", "RUNNING", ["t-new"], now)
    reader = _Reader(conv={
        "c-old": [{"name": "resolved", "verdict": "PASS", "value": 0.9}],
        "c-new": [{"name": "resolved", "verdict": "PASS", "value": 0.5}],
    })
    gate = _svc(db, reader=reader).grade_scenarios("new")
    assert any(w.startswith("score drop: resolved -0.40") for w in gate.warnings)


def test_zero_max_score_drop_passes_unchanged_scores(db, monkeypatch):  # noqa: F811
    gate = _run(db, monkeypatch, 0.0, old=0.9, new=0.9)
    assert gate.status == "PASS"
    assert not any(w.startswith("score drop:") for w in gate.warnings or [])


def test_zero_max_score_drop_blocks_any_decrease(db, monkeypatch):  # noqa: F811
    gate = _run(db, monkeypatch, 0.0, old=0.9, new=0.85)
    assert gate.status == "FAIL"


# ── an evaluator that errored cannot be compared ─────────────────────────────

_NOT_CHECKED = (
    "score drop not checked: goal errored in this run (1 scenario), "
    "nothing to compare with the last green gate"
)
_ERRORED = {"name": "goal", "verdict": "ERROR", "value": None}
_BASE = {"name": "goal", "verdict": "PASS", "value": 0.9}
# A valid grade next to the error, so the conversation itself still passes.
_OK = {"name": "turn_ok", "verdict": "PASS", "value": None}


def _run_rows(db, monkeypatch, old, turns, max_score_drop=None):  # noqa: F811
    """`old`: baseline score rows. `turns`: score rows of each turn in the current run."""
    from datetime import datetime, timedelta, timezone

    monkeypatch.setattr(settings, "gate_scenario_span_grace_s", 0)
    db.add(models.Scenario(id="sc1", project_id=PROJECT, agent_id="a1", title="s", kind="SCRIPTED", turns=[]))
    now = datetime.now(timezone.utc)
    ids = [f"t-new-{i}" for i in range(len(turns))]
    _gate(db, "old", "PASS", ["t-old"], now - timedelta(days=1))
    _gate(db, "new", "RUNNING", ids, now)
    reader = _Reader(scores={"t-old": old, **dict(zip(ids, turns))})
    return _svc(db, reader=reader).grade_scenarios("new", max_score_drop=max_score_drop)


@pytest.mark.parametrize(
    "max_score_drop, block_on_warnings, status",
    [(0.1, False, "INCOMPLETE"), (None, True, "INCOMPLETE"), (None, False, "PASS")],
)
def test_judge_error_on_this_run(db, monkeypatch, max_score_drop, block_on_warnings, status):  # noqa: F811
    monkeypatch.setattr(settings, "gate_block_on_warnings", block_on_warnings)
    gate = _run_rows(db, monkeypatch, [_BASE], [[_ERRORED, _OK]], max_score_drop)
    assert gate.status == status
    assert gate.warnings == [_NOT_CHECKED]


def test_valid_score_on_another_turn_prevents_the_warning(db, monkeypatch):  # noqa: F811
    gate = _run_rows(db, monkeypatch, [_BASE], [[_ERRORED], [_BASE]], 0.1)
    assert gate.status == "PASS" and not gate.warnings


def test_repeated_errors_warn_once(db, monkeypatch):  # noqa: F811
    gate = _run_rows(db, monkeypatch, [_BASE], [[_ERRORED, _ERRORED, _OK], [_ERRORED]], 0.1)
    assert gate.warnings == [_NOT_CHECKED]


def test_a_real_drop_outranks_an_unchecked_score(db, monkeypatch):  # noqa: F811
    other = {"name": "tone", "verdict": "PASS", "value": 0.9}
    gate = _run_rows(db, monkeypatch, [_BASE, other], [[_ERRORED, {**other, "value": 0.5}]], 0.1)
    assert gate.status == "FAIL"
    assert _NOT_CHECKED in gate.warnings


@pytest.mark.parametrize(
    "old, new",
    [
        ([_BASE], [{**_ERRORED, "verdict": "SKIP"}]),
        ([_BASE], []),
        ([], [_ERRORED]),
        ([_ERRORED], [_ERRORED]),
        ([{**_BASE, "name": "other"}], [_ERRORED]),
        ([{**_BASE, "value": 900.0}], [_ERRORED]),
        ([{**_BASE, "name": "tracely.scenario.x"}], [{**_ERRORED, "name": "tracely.scenario.x"}]),
    ],
    ids=["skip", "missing", "no-baseline", "errored-baseline", "other-name", "off-scale", "scenario"],
)
def test_no_unchecked_warning(db, monkeypatch, old, new):  # noqa: F811
    gate = _run_rows(db, monkeypatch, old, [[*new, _OK]], 0.1)
    assert gate.status == "PASS" and not gate.warnings


def test_an_advisory_evaluator_error_is_ignored(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(repositories, "advisory_score_names", lambda *_: ["goal"])
    gate = _run_rows(db, monkeypatch, [_BASE], [[_ERRORED, _OK]], 0.1)
    assert gate.status == "PASS" and not gate.warnings