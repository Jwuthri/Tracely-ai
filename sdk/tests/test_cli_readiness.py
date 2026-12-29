from tracely_sdk import cli


def test_readiness_comment_is_explicit_and_bound_to_pr_head(monkeypatch):
    monkeypatch.setattr(cli, "gh_context", lambda: ("org/repo", "abc", 32))
    monkeypatch.setenv("GITHUB_TOKEN", "dummy")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    calls = []
    monkeypatch.setattr(
        cli.GitHub, "upsert_comment", lambda self, *args: calls.append(args) or True
    )
    obj = dict(
        agent="orders",
        ref="abc",
        status="READY",
        checks=[
            dict(name=name, status="PASS", detail="20 checked")
            for name in (
                "Regression gate",
                "Petri safety",
                "Failure rate",
                "p95 latency",
                "Cost per trace",
            )
        ],
    )
    monkeypatch.setattr(cli, "_get_json", lambda url, key: obj)
    cmd = ["readiness", "orders"]
    assert cli.main(cmd) == 0 and not calls
    assert cli.main(cmd + ["--sha", "other"]) == 2
    assert cli.main(cmd + ["--github"]) == 0
    assert len(calls) == 1 and "Petri safety" in calls[0][2]
    obj["checks"][0]["status"] = "BLOCKED"
    assert cli.main(cmd) == 2
    obj["status"] = "BLOCKED"
    assert cli.main(cmd) == 1
    obj["ref"] = "wrong"
    assert cli.main(cmd) == 2


def test_confidence_rejects_legacy_report(monkeypatch):
    sha = "a" * 40
    monkeypatch.setattr(cli, "gh_context", lambda: ("org/repo", sha, 32))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    checks = [dict(name=n, status="PASS") for n in (
        "Regression gate", "Petri safety", "Failure rate", "p95 latency", "Cost per trace"
    )]

    evidence = {}

    def load(url, key):
        assert "confidence=true" in url
        return dict(agent="orders", ref=sha, status="READY", checks=checks, **evidence)

    monkeypatch.setattr(cli, "_get_json", load)
    cmd = ["readiness", "orders", "--confidence"]
    assert cli.main(cmd) == 2
    checks.extend(dict(name=n, status="PASS") for n in ("Build replay", "Candidate audit"))
    assert cli.main(cmd) == 2
    evidence.update(audit_run_ids=["run"], gate=dict(
        ref=sha, fresh=True, status="PASS", total=1, passed=1, skipped=0, incomplete=0, failed=0
    ))
    assert cli.main(cmd) == 0
    checks[-1]["status"] = "INSUFFICIENT_EVIDENCE"
    assert cli.main(cmd) == 2
