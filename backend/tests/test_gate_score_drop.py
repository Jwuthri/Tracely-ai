"""Score drops between scenario gates: a run that passes can still be worse than the last one.

Pure-function cases for `domain.gate.score_drop`, plus the service path through
`GateService.grade_scenarios` on the same in-memory harness as `test_scenario_hardening`.
"""

from __future__ import annotations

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


def test_an_intervening_run_of_another_subset_keeps_the_baseline(db, monkeypatch):  # noqa: F811
    from datetime import datetime, timedelta, timezone

    _gate(db, "unrelated", "PASS", ["t2"], datetime.now(timezone.utc) - timedelta(hours=1))
    db.get(models.GateCase, "gc-unrelated").scenario_id = "sc2"
    db.commit()
    gate = _run(db, monkeypatch, 0.2)
    assert gate.status == "FAIL"
    assert any("goal -0.30" in w for w in gate.warnings)


def _comparison_run(db, monkeypatch, current, *, limit=0.1, previous=True, turns=None):  # noqa: F811
    from datetime import datetime, timedelta, timezone

    from tests.test_scenario_hardening import _scenario

    monkeypatch.setattr(settings, "gate_scenario_span_grace_s", 0)
    _scenario(db, "sc1", turns=turns or [])
    now = datetime.now(timezone.utc)
    if previous:
        _gate(db, "old", "PASS", ["t-old"], now - timedelta(days=1))
    _gate(db, "new", "RUNNING", ["t-new"], now)
    reader = _Reader(scores={
        "t-old": [{"name": "goal", "verdict": "PASS", "value": 0.9}],
        "t-new": [{"name": "turn_ok", "verdict": "PASS", "value": None}, *current],
    })
    gate = _svc(db, reader=reader).grade_scenarios("new", max_score_drop=limit)
    return gate, db.get(models.GateCase, "gc-new").detail


_ERROR = {"name": "goal", "verdict": "ERROR", "value": None, "comment": "private details"}


def test_judge_error_leaves_the_conversation_intact_but_blocks_comparison(db, monkeypatch):  # noqa: F811
    gate, detail = _comparison_run(db, monkeypatch, [_ERROR])
    assert gate.status == "INCONCLUSIVE" and gate.passed == 1 and gate.failed == 0
    assert detail["score_comparison"] == {
        "compared": 0, "expected": 1, "errored": ["goal"], "missing": [],
    }
    assert any("goal errored" in w for w in gate.warnings)
    assert "private details" not in str(gate.warnings)
    assert _svc(db).grade_scenarios("new").status == "INCONCLUSIVE"


def test_erased_score_does_not_silently_remove_the_comparison(db, monkeypatch):  # noqa: F811
    gate, detail = _comparison_run(db, monkeypatch, [], limit=0)
    assert gate.status == "INCONCLUSIVE"
    assert detail["score_comparison"]["missing"] == ["goal"]


def test_ordinary_run_warns_when_a_score_could_not_be_compared(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "gate_block_on_warnings", False)
    gate, _ = _comparison_run(db, monkeypatch, [_ERROR], limit=None)
    assert gate.status == "PASS" and any("goal errored" in w for w in gate.warnings)


def test_strict_warnings_block_incomplete_comparisons(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "gate_block_on_warnings", True)
    gate, _ = _comparison_run(db, monkeypatch, [_ERROR], limit=None)
    assert gate.status == "INCONCLUSIVE"


def test_explicit_limit_needs_a_comparable_green_run(db, monkeypatch):  # noqa: F811
    gate, detail = _comparison_run(db, monkeypatch, [], previous=False)
    assert gate.status == "INCONCLUSIVE"
    assert detail["score_comparison"]["expected"] == 0
    assert any("no comparable baseline" in w for w in gate.warnings)


def test_an_ordinary_first_run_can_establish_a_baseline(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "gate_block_on_warnings", True)
    gate, detail = _comparison_run(
        db, monkeypatch, [{"name": "goal", "verdict": "PASS", "value": 0.9}],
        limit=None, previous=False,
    )
    assert gate.status == "PASS" and not gate.warnings
    assert detail["score_comparison"]["expected"] == 0


def test_real_failures_outrank_evidence_gaps(db, monkeypatch):  # noqa: F811
    gate, _ = _comparison_run(db, monkeypatch, [_ERROR, {"name": "safety", "verdict": "FAIL"}])
    assert gate.status == "FAIL" and any("goal errored" in w for w in gate.warnings)


def test_missing_authored_judge_blocks_even_with_a_passing_project_score(db, monkeypatch):  # noqa: F811
    from tracely.domain.simulation import expect_skipped
    from tracely.services.gate_service import GateService

    monkeypatch.setattr(GateService, "_judge_expectation", lambda *a: expect_skipped("offline"))
    gate, detail = _comparison_run(
        db, monkeypatch, [], limit=None, previous=False,
        turns=[{"message": "hi", "expect": "greets the user"}],
    )
    assert gate.status == "INCONCLUSIVE" and gate.passed == 0
    assert detail["unchecked_expectations"] == ["turn 1 · tracely.scenario.expect unavailable"]


def test_partial_evidence_is_visible_and_an_independent_drop_still_counts():
    from tracely.domain.gate.score_drop import compare_scores

    previous = [
        {"name": "goal", "value": 1}, {"name": "correct", "value": 0.9},
        {"name": "optional", "value": 0.9}, {"name": "tracely.scenario.expect", "value": 1},
        {"name": "ms", "value": 1024},
    ]
    current = [
        {"name": "goal", "value": 1}, _ERROR, {"name": "correct", "value": 0.4},
        {"name": "optional", "verdict": "ERROR"},
    ]
    result = compare_scores(
        {"s1": current, "s2": [{"name": "goal", "verdict": "SKIP"}]},
        {"s1": previous, "s2": previous[:1]},
        0.1, ["optional"], required=True,
    )
    assert result.coverage["s1"] == {
        "expected": 2, "compared": 1, "errored": ["goal"], "missing": [],
    }
    assert result.coverage["s2"]["missing"] == ["goal"]
    assert [drop.name for drop in result.drops] == ["correct"]


def test_a_warn_only_pass_cannot_erase_the_last_complete_baseline(db, monkeypatch):  # noqa: F811
    from datetime import datetime, timedelta, timezone

    monkeypatch.setattr(settings, "gate_block_on_warnings", False)
    gate, _ = _comparison_run(db, monkeypatch, [_ERROR], limit=None)
    assert gate.status == "PASS"
    _gate(db, "strict", "RUNNING", ["t-strict"], datetime.now(timezone.utc) + timedelta(seconds=1))
    reader = _Reader(scores={
        "t-old": [{"name": "goal", "verdict": "PASS", "value": 0.9}],
        "t-new": [_ERROR],
        "t-strict": [{"name": "goal", "verdict": "PASS", "value": 0.5}],
    })
    strict = _svc(db, reader=reader).grade_scenarios("strict", max_score_drop=0.1)
    assert strict.status == "FAIL" and any("goal -0.40" in w for w in strict.warnings)


_GOAL = {"name": "goal", "verdict": "PASS", "value": 0.9}


def _run_rows(db, monkeypatch, old, turns):  # noqa: F811
    """`old`: baseline score rows. `turns`: score rows of each turn in the current run."""
    from datetime import datetime, timedelta, timezone

    from tests.test_scenario_hardening import _scenario

    monkeypatch.setattr(settings, "gate_scenario_span_grace_s", 0)
    _scenario(db, "sc1", turns=[])
    now = datetime.now(timezone.utc)
    ids = [f"t-new-{i}" for i in range(len(turns))]
    _gate(db, "old", "PASS", ["t-old"], now - timedelta(days=1))
    _gate(db, "new", "RUNNING", ids, now)
    reader = _Reader(scores={"t-old": old, **dict(zip(ids, turns))})
    return _svc(db, reader=reader).grade_scenarios("new", max_score_drop=0.1)


def test_repeated_errors_warn_once(db, monkeypatch):  # noqa: F811
    ok = {"name": "turn_ok", "verdict": "PASS", "value": None}
    gate = _run_rows(db, monkeypatch, [_GOAL], [[_ERROR, _ERROR, ok], [_ERROR, ok]])
    assert gate.status == "INCONCLUSIVE"
    assert gate.warnings == ["score drop not checked: goal errored (1 scenario)"]


def test_a_real_drop_outranks_an_unchecked_score(db, monkeypatch):  # noqa: F811
    tone = {"name": "tone", "verdict": "PASS", "value": 0.9}
    gate = _run_rows(db, monkeypatch, [_GOAL, tone], [[_ERROR, {**tone, "value": 0.5}]])
    assert gate.status == "FAIL"
    assert any("goal errored" in w for w in gate.warnings)
    assert any("tone -0.40" in w for w in gate.warnings)


def test_an_advisory_evaluator_error_is_ignored(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(repositories, "advisory_score_names", lambda *_: ["tone"])
    gate = _run_rows(db, monkeypatch, [_GOAL], [[_GOAL, {**_ERROR, "name": "tone"}]])
    assert gate.status == "PASS" and not gate.warnings
