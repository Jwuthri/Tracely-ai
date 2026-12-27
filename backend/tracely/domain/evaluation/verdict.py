"""The single roll-up-verdict policy.

A trace / turn / session / trend counts as **failing** iff it has a `FAIL` on a *non-advisory*
evaluator. "Advisory" evaluators (e.g. the subjective answer-quality judge) still record their
verdict and show their pill, but a FAIL on one does NOT flip the roll-up — that judgment is shown
per-score, not as a structural failure of the run.

This replaces the old `name != 'tracely.run.quality'` magic string (which special-cased one judge
and was applied to the threads-list dot but not the trace badge or session verdict, so the same
trace could show a green dot in the list and "EVALS FAIL" on its detail page). The advisory set is
now a per-evaluator property (`config.advisory`) and this is the ONE place the Python read paths
apply it; the ClickHouse readers apply the identical rule in SQL via `name NOT IN {advisory}`.

ERROR and SKIP record failed or skipped attempts. NOT_RUN is a conditional exclusion, which
must replace an obsolete grade when the condition changes. All three are ungraded. An empty
verdict can still be a real informational result. The SQL roll-ups use the same exclusions.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

# The verdict of a grade that was attempted and failed. Never PASS, never FAIL, never "graded".
ERROR = "ERROR"
UNGRADED = frozenset({ERROR, "SKIP", "NOT_RUN"})


def is_failing(scores: Iterable[dict], advisory: Sequence[str]) -> bool:
    """True iff any score is a FAIL on an evaluator not in the advisory set."""
    adv = set(advisory)
    return any(s.get("verdict") == "FAIL" and s.get("name") not in adv for s in scores)


def rollup_verdict(scores: Iterable[dict], advisory: Sequence[str]) -> str | None:
    """The roll-up shown on a trace/turn: FAIL if any non-advisory FAIL, else PASS, else None when
    there are no scores at all (nothing graded yet → no badge). Unexecuted checks and failed attempts do not count."""
    scores = [s for s in scores if s.get("verdict") not in UNGRADED and s.get("graded", True)]
    if not scores:
        return None
    return "FAIL" if is_failing(scores, advisory) else "PASS"


def trace_grade(scores: Iterable[dict], advisory: Sequence[str]) -> str:
    """Display coverage separately from the legacy binary failure roll-up.

    An explicit failure wins. An error or skipped attempt must not be hidden
    by another judge's pass. Conditional exclusions and labels are neutral.
    """
    outcomes = {s.get("verdict") for s in scores if s.get("name") not in advisory}
    if "FAIL" in outcomes:
        return "FAIL"
    if "ERROR" in outcomes:
        return "ERROR"
    if "PASS" in outcomes and "SKIP" not in outcomes:
        return "PASS"
    return "UNGRADED"
