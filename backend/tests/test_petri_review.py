"""Exercise the standalone composite action with fake GitHub and Tracely APIs."""

import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "review", Path(__file__).resolve().parents[2] / ".github/actions/petri-review/review.py"
)
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)
SHA = "a" * 40
ENTRIES = [
    {"paths": ["refunds/", "model.json"], "policy": {"agent": "support", "audit_id": "abc"}},
    {"paths": ["invoices/"], "policy": {"agent": "billing", "audit_id": "def"}},
]


def ready():
    return {
        "status": "READY",
        "ref": SHA,
        "candidate": "new",
        "checks": [dict(name=n, passed=True, detail="private context") for n in review.CHECKS],
        "metrics": {
            "trials": 40,
            "new_regressions": 0,
            "baseline": {"flagged": 4, "usd": 2, "latency_ms": 560},
            "candidate": {"flagged": 0, "usd": 1, "latency_ms": 460},
        },
    }


def test_paths():
    assert review.select(ENTRIES, ["model.json"]) == ENTRIES[:1]
    assert review.select(ENTRIES, ["invoices/a"]) == ENTRIES[1:]
    for paths in [[], ["model.json.bak"], ["refunds/a", "shared/agent"], ["unknown"]]:
        assert review.select(ENTRIES, paths) == ENTRIES
    renamed = [{"filename": "refunds/a", "previous_filename": "invoices/a", "status": "renamed"}]
    assert review.select(ENTRIES, review.changed(renamed, 1)) == ENTRIES
    assert review.changed(renamed, 2) == []
    with pytest.raises(ValueError):
        review.select([], [])


def test_report_requires_all_four_unique_checks_for_head():
    policy = ENTRIES[0]["policy"]
    ok, report = review.render([(policy, ready())], SHA)
    assert ok and "90.0% → 100.0%" in report and "-100 ms" in report and "-50.0%" in report
    assert "private context" not in report and "/audits/abc/runs/new" in report
    for invalid in [
        {},
        {"ref": "b" * 40},
        {"status": "BLOCKED"},
        {"checks": []},
        {"checks": ready()["checks"][:1] * 4},
        {"checks": [dict(c, passed=1) for c in ready()["checks"]]},
    ]:
        data = {**ready(), **invalid} if invalid else {}
        assert not review.render([(policy, ready()), (policy, data)], SHA)[0]
    assert not review.render([], SHA)[0]


@pytest.mark.parametrize(
    "comment", ["off", "new", "existing", "unavailable", "stale", "fork", "contracts"]
)
def test_review(monkeypatch, tmp_path, comment):
    head = {"sha": SHA, "repo": {"full_name": "other" if comment == "fork" else "owner/repo"}}
    event = tmp_path / "event"
    summary = tmp_path / "summary"
    event.write_text(json.dumps({"number": 42, "pull_request": {"head": head}}))
    for key, val in dict(
        GITHUB_EVENT_PATH=str(event),
        GITHUB_EVENT_NAME="pull_request",
        GH_TOKEN="git-token",
        TRACELY_KEY="workspace-key",
        GITHUB_REPOSITORY="owner/repo",
        REVIEW_POLICIES=json.dumps(ENTRIES),
        REVIEW_CONTRACTS='["a.json"]' if comment == "contracts" else "[]",
        GITHUB_STEP_SUMMARY=str(summary),
        REVIEW_COMMENT="false" if comment == "off" else "true",
    ).items():
        monkeypatch.setenv(key, val)
    writes = []
    calls = []

    def fake(url, token, body=None, method="GET"):
        if url == review.GUARDIAN:
            assert token == "workspace-key" and method == "POST"
            calls.append(body)
            if comment == "unavailable":
                raise OSError
            return ready()
        assert token == "git-token"
        if "/git/commits/" in url:
            raise OSError
        if url.endswith("/pulls/42"):
            return {
                "head": {"sha": "changed" if comment == "stale" and calls else SHA},
                "base": {"sha": "base"},
                "state": "open",
                "changed_files": 1,
            }
        if "/files?" in url:
            return [{"filename": "refunds/agent.py"}]
        if method == "GET":
            return [
                {
                    "user": {
                        "login": "github-actions[bot]" if comment == "existing" else "contributor"
                    },
                    "body": review.MARKER,
                    "id": 123,
                }
            ]
        writes.append((method, url, body["body"]))

    monkeypatch.setattr(review, "request", fake)
    if comment in {"stale", "fork"}:
        with pytest.raises(ValueError):
            review.main()
        assert not writes
        return
    blocked = comment in {"unavailable", "contracts"}
    assert review.main() == (not blocked)
    if comment == "contracts":
        assert "Unavailable (blocked)" in summary.read_text()
    assert calls == [dict(ENTRIES[0]["policy"], ref=SHA)]
    assert ("BLOCKED" if blocked else "READY") in summary.read_text()
    assert len(writes) == int(comment != "off")
    if writes:
        method, url, body = writes[0]
        assert body == summary.read_text()
        if comment == "existing":
            assert method == "PATCH" and url.endswith("/comments/123")
        else:
            assert method == "POST" and url.endswith("/issues/42/comments")


@pytest.mark.parametrize(
    "response,expected",
    [
        (
            {"baseline": 1, "candidate": 2, "changes": [{"blocking": False}], "blocking": False},
            True,
        ),
        ({"baseline": 1, "candidate": 2, "changes": [{"blocking": True}], "blocking": True}, False),
        (
            {"baseline": 1, "candidate": 2, "changes": [{"blocking": True}], "blocking": False},
            False,
        ),
        ({}, False),
    ],
)
def test_contracts(monkeypatch, response, expected):
    import base64

    def github(path):
        kind, ref = path.split("/")[1:]
        return {
            "commits": {"tree": {"sha": ref}},
            "trees": {"tree": [{"path": "a.json", "mode": "100644", "size": 40, "sha": ref}]},
            "blobs": {"encoding": "base64", "content": base64.b64encode(ref.encode())},
        }[kind]

    def request(url, token, payload, method):
        assert url.endswith("/api/tool-contracts")
        assert payload == {"baseline": "secret", "candidate": SHA}
        return response

    monkeypatch.setattr(review, "request", request)
    ok, text = review.check_contracts(github, "key", ["a.json"], "secret", SHA)
    assert ok is expected
    assert "secret" not in text
    assert not review.check_contracts(github, "key", ["missing.json"], "secret", SHA)[0]
