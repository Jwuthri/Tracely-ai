"""Aggregate production timing and prices without retaining per-trace observations."""

from datetime import UTC, datetime
from math import ceil, isfinite
from statistics import fmean


def _distribution(rows, field):
    values = sorted(
        float(value)
        for row in rows
        if (value := row.get(field)) is not None and isfinite(value) and 0 <= value <= 1e9
    )
    n = len(values)
    if n < 20:
        return {"n": n}
    # Equal-probability strata. Use upper boundaries for latency (preserves p95)
    # and within-stratum averages for cost, rescaled to retain the observed mean.
    edges = [ceil(i * n / 20) for i in range(21)]
    if field == "elapsed":
        bins = [values[i - 1] for i in edges[1:]]
    else:
        bins = [fmean(values[a:b]) for a, b in zip(edges, edges[1:])]
        scale = fmean(values) / fmean(bins) if any(bins) else 1
        bins = [value * scale for value in bins]
    return {"n": n, "bins": [round(value, 8) for value in bins]}


def summarize(rows):
    return {
        "traces": len(rows),
        "tools": sum(row["tools"] for row in rows),
        "failed": sum(row["failed"] for row in rows),
        "latency": _distribution(rows, "elapsed"),
        "cost": _distribution(rows, "usd"),
    }


def _utc(value):
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def compare(previous, rows, now):
    """Backtest the earlier traffic forecast on subsequent, disjoint observations."""
    if not previous.get("calibration"):
        return None
    cutoff = _utc(datetime.fromisoformat(previous["captured"]))
    fresh = [row for row in rows if row.get("started") and cutoff < _utc(row["started"]) <= now]
    if not fresh:
        return previous.get("comparison")
    # The newest tagged deployment is the target; never pool distinct releases.
    tagged = [row for row in fresh if row.get("version_key")]
    if tagged:
        latest = max(tagged, key=lambda row: (_utc(row["started"]), row["version_key"]))
        fresh = [row for row in tagged if row["version_key"] == latest["version_key"]]
    return {
        "forecast": previous["calibration"],
        "actual": summarize(fresh),
        "versioned": bool(tagged),
        "from": previous["captured"],
        "to": now.isoformat(),
    }
