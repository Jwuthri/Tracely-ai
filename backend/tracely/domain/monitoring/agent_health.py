"""Agent health compares adjacent windows and keeps the original baseline until recovery."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

from tracely.domain.monitoring.conditions import Verdict

SPIKES = ("latency_spike", "cost_spike", "failure_spike")
AGENT_TRIGGERS = ("agent_inactive", *SPIKES)


def condition_error(spec: dict) -> str:
    minutes = spec.get("window_minutes")
    inactive = spec["type"] == "agent_inactive"
    maximum = 43200 if inactive else 1440
    if type(minutes) is not int or not 5 <= minutes <= maximum:
        return f"window_minutes must be a whole number between 5 and {maximum}"
    if inactive:
        return ""
    samples = spec.get("min_samples")
    if type(samples) is not int or not 5 <= samples <= 1000000:
        return "min_samples must be a whole number between 5 and 1000000"
    threshold = spec.get("threshold")
    maximum = 1 if spec["type"] == "failure_spike" else 100
    if type(threshold) not in (float, int) or not 0 < threshold <= maximum:
        return f"threshold must be greater than zero and at most {maximum}"
    return ""


@dataclass(frozen=True)
class Observation:
    verdict: Verdict
    baseline: float | None = None


def inactive(now: datetime, last: datetime | None, minutes: int) -> Observation:
    if last is None:
        return Observation(Verdict(False, "No retained live traces", None, 0, "no_live_receipt"))
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    age = max(0, int((now - last).total_seconds() // 60))
    return Observation(
        Verdict(
            age >= minutes,
            f"Last live trace received {age} min ago (limit {minutes} min)",
            age,
            1,
        )
    )


def _metric(kind: str, window: dict) -> tuple[int, float]:
    if kind == "failure_spike":
        n = window["graded"]
        return n, window["failed"] / n if n else 0.0
    if kind == "cost_spike":
        return window["priced"], float(window["cost_usd"])
    return window["count"], float(window["latency_ms"])


def _label(kind: str, value: float) -> str:
    if kind == "failure_spike":
        return f"{value:.1%}"
    if kind == "cost_spike":
        return f"${value:.5f}"
    return f"{value:.1f} ms"


def spike(spec: dict, current: dict, previous: dict, frozen: float | None) -> Observation:
    """A moving baseline would report a sustained incident as recovered after one window."""
    kind = spec["type"]
    n, value = _metric(kind, current)
    before, baseline = _metric(kind, previous)
    minimum = spec["min_samples"]
    if n < minimum or (frozen is None and before < minimum):
        window, count = ("current", n) if n < minimum else ("baseline", before)
        return Observation(
            Verdict(
                False,
                f"Only {count} eligible traces in {window} window (need {minimum})",
                None,
                n,
                "min_samples_unmet",
            )
        )
    if frozen is not None:
        baseline = frozen
    if not math.isfinite(value) or not math.isfinite(baseline) or min(value, baseline) < 0:
        return Observation(Verdict(False, "Metric unavailable", None, n, "invalid_measurement"))
    if kind != "failure_spike" and baseline == 0:
        return Observation(Verdict(False, "No positive baseline", None, n, "zero_baseline"))
    label = {
        "failure_spike": "Failure rate",
        "cost_spike": "Mean cost per priced trace",
        "latency_spike": "p95 latency",
    }[kind]
    # A zero failure rate is a valid baseline. Compare percentage points, not ratios.
    threshold = spec["threshold"]
    limit = baseline + threshold if kind == "failure_spike" else baseline * (1 + threshold)
    summary = (
        f"{label} {_label(kind, value)} vs {_label(kind, baseline)} baseline "
        f"over {n} traces in {spec['window_minutes']} min"
    )
    return Observation(
        Verdict(value > limit and not math.isclose(value, limit), summary, value, n), baseline
    )
