"""The unified roll-up-verdict policy: a non-advisory FAIL flips the roll-up; an advisory FAIL
(e.g. the subjective answer-quality judge) is shown per-score but does not. This is the single
definition the threads dot / trace badge / session verdict / trends counters all share, so they
can never disagree the way they used to (green dot in the list, "EVALS FAIL" on the detail page)."""

from __future__ import annotations

from tracely.domain.evaluation.verdict import is_failing, rollup_verdict

STRUCTURAL = "tracely.run.tool_consistency"
QUALITY = "tracely.run.quality"


def test_no_scores_yields_no_verdict():
    assert rollup_verdict([], []) is None
    assert rollup_verdict([], [QUALITY]) is None


def test_structural_fail_flips_rollup():
    scores = [{"name": STRUCTURAL, "verdict": "FAIL"}]
    assert is_failing(scores, [QUALITY]) is True
    assert rollup_verdict(scores, [QUALITY]) == "FAIL"


def test_advisory_fail_does_not_flip_rollup():
    scores = [{"name": QUALITY, "verdict": "FAIL"}]
    assert is_failing(scores, [QUALITY]) is False
    # the same trace with the quality judge NOT advisory would be FAIL — proving it's the flag, not the name
    assert rollup_verdict(scores, [QUALITY]) == "PASS"
    assert rollup_verdict(scores, []) == "FAIL"


def test_mixed_advisory_and_structural():
    scores = [
        {"name": QUALITY, "verdict": "FAIL"},
        {"name": STRUCTURAL, "verdict": "PASS"},
    ]
    assert rollup_verdict(scores, [QUALITY]) == "PASS"
    scores.append({"name": "tracely.run.latency_ms", "verdict": "FAIL"})
    assert rollup_verdict(scores, [QUALITY]) == "FAIL"  # a non-advisory FAIL still flips it


def test_a_judge_error_is_not_a_grade():
    """A failed judge call (verdict ERROR) used to be read as graded, so a provider outage turned
    a judge-only item PASS. It is shown, but the roll-up drops it first."""
    from tracely.domain.evaluation.verdict import ERROR
    from tracely.domain.simulation import conversation_verdict

    only_error = [{"name": "judge", "verdict": ERROR}]
    assert rollup_verdict(only_error, []) is None
    assert conversation_verdict(only_error, []) == "UNGRADED"
    # beside a real grade it changes nothing
    assert rollup_verdict(only_error + [{"name": "tool_ok", "verdict": "FAIL"}], []) == "FAIL"
    assert conversation_verdict(only_error + [{"name": "tool_ok", "verdict": "PASS"}], []) == "PASS"


def test_a_failed_regrade_does_not_replace_a_fail():
    """The score id is deterministic, so writing the ERROR of a failed re-grade replaced the FAIL it
    was retrying and turned the trace green. The ClickHouse writer keeps the FAIL."""
    from tracely.domain.evaluation.results import EvalResult
    from tracely.infrastructure.clickhouse import score_writer as sw_mod

    fail_id = sw_mod.ScoreWriter.eval_score_id("t1", "c1", "judge", "TRACE", "")

    class _Client:
        def __init__(self):
            self.queries, self.inserted = [], []

        def query(self, sql, parameters=None):
            self.queries.append(parameters)
            held = [i for i in parameters["ids"] if i == fail_id]
            return type("R", (), {"result_rows": [(i,) for i in held]})()

    client = _Client()
    inserted: list = []
    orig = sw_mod.insert_rows
    sw_mod.insert_rows = lambda c, table, cols, rows: inserted.extend(rows)
    try:
        sw = sw_mod.ScoreWriter(client)  # type: ignore[arg-type]
        error = EvalResult("judge", "TRACE", "ERROR", data_type="TEXT", string_value="Error", graded=False, error=True)
        other = EvalResult("judge", "TRACE", "ERROR", target_span_id="s9", graded=False, error=True)
        sw.write_eval_scores("p", "t1", "t1", [error, other], thread_id="c1")
        # a scenario check that was not judged on redelivery (SKIP) is held back the same way
        skip = EvalResult("judge", "TRACE", "SKIP", comment="the judge errored")
        sw.write_eval_scores("p", "t1", "t1", [skip], thread_id="c1")
    finally:
        sw_mod.insert_rows = orig
    written = {row[1] for row in inserted}
    assert fail_id not in written  # the FAIL stays
    assert sw_mod.ScoreWriter.eval_score_id("t1", "c1", "judge", "TRACE", "s9") in written  # nothing to keep: shown

    # a PASS/FAIL result is written without asking
    client.queries.clear()
    sw_mod.insert_rows = lambda c, table, cols, rows: None
    try:
        sw.write_eval_scores("p", "t1", "t1", [EvalResult("judge", "TRACE", "PASS")], thread_id="c1")
    finally:
        sw_mod.insert_rows = orig
    assert client.queries == []


def test_skipped_judges_are_not_grades_but_informational_labels_are():
    skipped = [{"verdict": "NOT_RUN"}, {"verdict": "SKIP"}, {"verdict": "", "graded": False}]
    assert rollup_verdict(skipped, []) is None
    assert rollup_verdict(skipped + [{"verdict": "", "string_value": "refund"}], []) == "PASS"
    assert rollup_verdict(skipped + [{"verdict": "FAIL"}], []) == "FAIL"
