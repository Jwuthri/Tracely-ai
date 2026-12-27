"""Issue ranking and execution comparison, independent of the storage adapter."""

from datetime import timedelta
from itertools import zip_longest
from math import log2


def metrics(rows, population, end, days, severity, regressed):
    buckets = [0] * 14
    today = prior = 0
    for r in rows:
        age = (end - r["ts"]) / timedelta(days=1)
        if 0 <= age < 1:
            today += 1
        elif 1 <= age < 2:
            prior += 1
        buckets[max(0, min(13, 13 - int(age * 14 / days)))] += 1
    users = len({r["uid"] for r in rows if r["uid"]})
    affected = len({r["thread_id"] for r in rows if r["env"] in ("prod", "production")})
    reach = affected / population if population else 0
    severity_rank = {"critical": 4, "high": 3, "medium": 2, "low": 1}.get(severity.lower(), 0)
    growth = max(0, today - prior)
    priority = (
        severity_rank * 15
        + 20 * bool(regressed)
        + 25 * reach
        + 5 * log2(1 + growth)
        + 3 * log2(1 + users)
        + 2 * log2(1 + len(rows))
    )
    return dict(
        count=len(rows),
        today=today,
        prior=prior,
        users=users,
        population=population,
        affected=affected,
        reach=reach if population else None,
        trending=today >= 3 and growth >= max(2, prior * 0.5),
        buckets=buckets,
        priority=round(priority),
        severity_rank=severity_rank,
    )


def steps(spans):
    def step(span):
        return dict(
            name=span.get("name") or span.get("type") or "Run",
            kind=span.get("type", ""),
            id=span.get("span_id", ""),
            error=span.get("level") == "ERROR",
            message=(span.get("status_message") or "")[:350],
            model=span.get("model_id", ""),
        )

    calls = [
        step(s) for s in spans if s.get("type") in ("TOOL", "GENERATION") or s.get("level") == "ERROR"
    ]
    return calls or [step(s) for s in spans[:1]]


def divergence(failing, passing):
    for i, (a, b) in enumerate(zip_longest(failing, passing)):
        if not a or not b or any(a[k] != b[k] for k in ("name", "kind", "error", "model")):
            return i
    return None
