"""Shared statistics for matched, ordered examples. No model calls."""

import hashlib
import json
import math


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(rows):
    return hashlib.sha256(canonical(rows).encode()).hexdigest()


def _rate(k, n):
    if not n:
        return dict(rate=None, interval=None)
    z = 1.95996398454
    p = k / n
    center = (k + z * z / 2) / (n + z * z)
    radius = z * math.sqrt(n * p * (1 - p) + z * z / 4) / (n + z * z)
    return dict(rate=p, interval=[max(0, center - radius), min(1, center + radius)])


def _paired_test(a, b):
    # Two-sided exact McNemar test, summing from the smaller tail's largest term.
    n, k = a + b, min(a, b)
    if abs(a - b) <= 1:
        return 1.0
    term = math.exp(
        math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1) - n * math.log(2)
    )
    total = term
    while k and term > total * 1e-16:
        term *= k / (n - k + 1)
        total += term
        k -= 1
    return min(1.0, 2 * total)


def paired(left, right, *, offset=0, limit=None):
    if len(left) != len(right):
        raise ValueError("Compare the same number of examples")
    changes = []
    counts = dict(fixed=0, regressed=0, both_pass=0, both_fail=0, ungraded=0)
    by_evaluator = {}
    for index, (a, b) in enumerate(zip(left, right)):
        x, y = a["verdict"], b["verdict"]
        if "INCOMPLETE" in (x, y):
            key = "ungraded"
        elif x == y:
            key = "both_pass" if x == "PASS" else "both_fail"
        else:
            key = "fixed" if y == "PASS" else "regressed"
        counts[key] += 1
        changed = []
        for name, v in a["scores"].items():
            w = b["scores"].get(name)
            metrics = by_evaluator.setdefault(name, dict(fixed=0, regressed=0, ungraded=0))
            if None in (v, w):
                metrics["ungraded"] += 1
            elif v != w:
                metrics["fixed" if w else "regressed"] += 1
            if v != w:
                changed.append(name)
        if changed or x != y:
            changes.append(
                dict(position=index, change=key, baseline=a, candidate=b, evaluators=changed)
            )
    n = len(left) - counts["ungraded"]
    fixed, regressed = counts["fixed"], counts["regressed"]
    return dict(
        **counts,
        graded=n,
        baseline=_rate(counts["both_pass"] + regressed, n),
        candidate=_rate(counts["both_pass"] + fixed, n),
        delta=(fixed - regressed) / n if n else None,
        p_value=_paired_test(fixed, regressed) if n else None,
        evaluators=by_evaluator,
        changed=len(changes),
        changes=changes[offset : None if limit is None else offset + limit],
    )


def insights(rows):
    """Aggregate grades and measured values without retaining prompt content."""
    categories = {}
    failures = {}
    latencies = []
    costs = []
    retries = 0
    for index, r in enumerate(rows):
        category = r.get("category") or "Uncategorized"
        bucket = categories.setdefault(category, dict(passed=0, failed=0, ungraded=0))
        verdict = r["verdict"]
        bucket[{"PASS": "passed", "FAIL": "failed", "INCOMPLETE": "ungraded"}[verdict]] += 1
        if verdict == "FAIL":
            checks = tuple(sorted(k for k, v in r["scores"].items() if v is False))
            cluster = failures.setdefault(
                (category, checks),
                dict(category=category, checks=list(checks), count=0, examples=[]),
            )
            cluster["count"] += 1
            if len(cluster["examples"]) < 5:
                cluster["examples"].append(index + 1)
        if r.get("latency_ms") is not None:
            latencies.append(r["latency_ms"])
        if r.get("cost_usd") is not None:
            costs.append(r["cost_usd"])
        retries += r.get("attempts", 1) - 1
    latencies.sort()
    passed = sum(c["passed"] for c in categories.values())
    failed = sum(c["failed"] for c in categories.values())
    clusters = sorted(failures.values(), key=lambda c: -c["count"])
    summary = f"{passed} passed, {failed} failed, {len(rows) - passed - failed} ungraded."
    if clusters:
        top = clusters[0]
        summary += f" Most common failure in {top['category']} · {', '.join(top['checks']) or 'flagged'} ({top['count']})."
    return dict(
        total=len(rows),
        pass_rate=passed / (passed + failed) if passed + failed else None,
        passed=passed,
        failed=failed,
        categories=categories,
        clusters=clusters,
        summary=summary,
        cost_usd=math.fsum(costs) if costs else None,
        cost_samples=len(costs),
        mean_cost_usd=math.fsum(costs) / len(costs) if costs else None,
        latency_ms=sum(latencies) / len(latencies) if latencies else None,
        p95_ms=latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else None,
        retries=retries,
    )


def matched_metrics(left, right):
    """Keep the denominator identical across quality bars and paired statistics."""

    def comparable(rows, other):
        return insights(
            [
                dict(row, verdict="INCOMPLETE") if peer["verdict"] == "INCOMPLETE" else row
                for row, peer in zip(rows, other)
            ]
        )

    return {"baseline": comparable(left, right), "candidate": comparable(right, left)}
