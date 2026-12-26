"""Evaluator score drops between two gate runs — pure, no I/O.

A scenario gate that passes can still be worse than the last one: every conversation clears its
bar while the goal-completion judge slides from 0.9 to 0.6. Verdicts can't see that; means can.

Compared PER SCENARIO, then averaged over the scenarios both runs drove. Pooling all scores per
run instead would turn "this PR ran a different subset" into a fake regression (or hide a real
one). Only evaluators whose every value sits in [0, 1] are compared — a latency check scored in
milliseconds has no meaningful absolute "drop" on the same scale as a judge's 0.8.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from tracely.domain.evaluation.verdict import UNGRADED

# Per scenario id → per score name → raw values (one per graded turn / conversation).
ScoreTable = Mapping[str, Mapping[str, Sequence[float]]]

_EPS = 1e-9


@dataclass(frozen=True)
class ScoreDrop:
    name: str
    baseline: float
    current: float
    scenarios: int

    @property
    def delta(self) -> float:
        return self.current - self.baseline

    def message(self) -> str:
        n = self.scenarios
        return (
            f"{self.name} {self.delta:+.2f} vs last green gate "
            f"({self.baseline:.2f}→{self.current:.2f}, {n} scenario{'s' if n != 1 else ''})"
        )


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs)


def score_drops(
    current: ScoreTable,
    baseline: ScoreTable,
    threshold: float,
    exclude: Sequence[str] = (),
) -> list[ScoreDrop]:
    """Evaluators whose mean fell by at least `threshold` (absolute) vs `baseline`, worst first.

    Only a strict decrease is a drop. `threshold=0` (`--max-score-drop 0`) means "no decrease
    allowed", so an unchanged mean must not be listed — `0 >= 0` would fail every gate whose
    scores simply held."""
    skip = set(exclude)
    per_name: dict[str, list[tuple[float, float]]] = {}
    unit_scale: dict[str, bool] = {}
    for sid, cur_scores in current.items():
        base_scores = baseline.get(sid)
        if not base_scores:
            continue
        for name, cur_vals in cur_scores.items():
            base_vals = base_scores.get(name)
            if name in skip or not cur_vals or not base_vals:
                continue
            in_unit = all(0.0 <= v <= 1.0 for v in (*cur_vals, *base_vals))
            unit_scale[name] = unit_scale.get(name, True) and in_unit
            per_name.setdefault(name, []).append((_mean(base_vals), _mean(cur_vals)))

    drops = []
    for name, pairs in per_name.items():
        if not unit_scale[name]:
            continue
        base = _mean([b for b, _ in pairs])
        cur = _mean([c for _, c in pairs])
        fell = base - cur
        if fell > _EPS and fell >= threshold - _EPS:
            drops.append(ScoreDrop(name, base, cur, len(pairs)))
    return sorted(drops, key=lambda d: d.delta)


@dataclass(frozen=True)
class Comparison:
    drops: list[ScoreDrop]
    coverage: dict[str, dict]
    warnings: list[str]


def _scores(rows: Sequence[dict], exclude: set[str]) -> tuple[dict[str, list[float]], set[str]]:
    """Return comparable means' inputs and failed attempts, even on partly graded traces."""
    values: dict[str, list[float]] = {}
    errors = set()
    for row in rows:
        name, verdict = row.get("name") or "", row.get("verdict")
        if not name or name in exclude or name.startswith("tracely.scenario."):
            continue
        if verdict == "ERROR":
            errors.add(name)
        if verdict not in UNGRADED and row.get("value") is not None and row.get("graded", True):
            values.setdefault(name, []).append(float(row["value"]))
    return {
        name: xs for name, xs in values.items()
        if name not in errors and all(0 <= x <= 1 for x in xs)
    }, errors


def compare_scores(
    current: Mapping[str, Sequence[dict]],
    baseline: Mapping[str, Sequence[dict]],
    threshold: float,
    exclude: Sequence[str] = (),
    *,
    required: bool,
) -> Comparison:
    """Audit the expected comparisons before computing deltas over complete pairs.

    A new suite can establish a baseline on an ordinary run. An explicit drop limit
    requires evidence on every selected scenario, including a usable green baseline.
    A missing score can never stand in for zero, or silently shrink the comparison.
    """
    skip = set(exclude)
    old, new, coverage = {}, {}, {}
    gaps: dict[str, int] = {}
    for sid, rows in current.items():
        previous, _ = _scores(baseline.get(sid, []), skip)
        scores, errors = _scores(rows, skip)
        old[sid], new[sid] = previous, scores
        missing = sorted(previous.keys() - scores.keys() - errors)
        reasons = [f"{name} errored" for name in sorted(errors)]
        reasons.extend(f"{name} has no comparable score" for name in missing)
        if required and not previous:
            reasons.append("no comparable baseline on the last green run")
        for reason in reasons:
            gaps[reason] = gaps.get(reason, 0) + 1
        coverage[sid] = {
            "expected": len(previous),
            "compared": len(previous.keys() & scores.keys()),
            "missing": missing,
            "errored": sorted(errors),
        }

    warnings = [
        f"score drop not checked: {reason} ({n} scenario{'s' if n != 1 else ''})"
        for reason, n in sorted(gaps.items())
    ]
    if required and not current:
        warnings.append("score drop not checked: no scenarios ran")
    return Comparison(score_drops(new, old, threshold), coverage, warnings)
