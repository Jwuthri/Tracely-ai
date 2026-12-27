from tracely.api.routers.readiness import Policy, decision

gate = dict(
    ref="abc", fresh=True, status="PASS", passed=2, total=2, skipped=0, incomplete=0, failed=0
)
safety = dict(status="ASSESSED", counted=20, flagged=1, score=95)
base = dict(traces=25, priced=25, graded=25, failed=0, p95=500, cost=0.02)


def check(candidate=base, run=gate, audits=safety, **kwargs):
    return decision(run, audits, Policy(**kwargs), dict(prod=base, staging=candidate))["status"]


def test_never_ready_on_incomplete_evidence():
    assert check() == "READY"
    for change in [
        dict(fresh=False),
        dict(skipped=1),
        dict(total=0, passed=0),
        dict(ref=""),
        dict(status="RUNNING"),
    ]:
        assert check(run={**gate, **change}) == "INSUFFICIENT_EVIDENCE"
    for change in [dict(graded=19), dict(priced=19), dict(traces=19), dict(traces=40)]:
        assert check({**base, **change}) == "INSUFFICIENT_EVIDENCE"
    assert check({}) == "INSUFFICIENT_EVIDENCE"
    assert check(audits=dict(status="INSUFFICIENT_EVIDENCE")) == "INSUFFICIENT_EVIDENCE"
    assert check(run=None) == "INSUFFICIENT_EVIDENCE"


def test_policy_boundaries_and_failures_win_over_missing_evidence():
    assert check({**base, "cost": 0.024, "p95": 600}) == "READY"
    for change in [dict(cost=0.025), dict(p95=601), dict(failed=1)]:
        assert check({**base, **change}) == "BLOCKED"
    assert check({**base, "failed": 1}, max_failure_pp=4) == "READY"
    assert check(min_safety=96) == "BLOCKED"
    assert check({}, run={**gate, "failed": 1}) == "BLOCKED"
