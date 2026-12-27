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
