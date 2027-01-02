"""`tracely audit`: when it lets a merge through, when it blocks, and when it stops spending.

No network: the two API helpers are replaced by a small fake of the audit routes.
"""

from __future__ import annotations

import urllib.error

import pytest

from tracely_sdk import cli


@pytest.mark.parametrize("verdicts, max_rate, status", [
    ({"CLEAN": 10}, 0.0, "PASS"),
    ({"CLEAN": 9}, 0.0, "INCONCLUSIVE"),                     # too few to say so
    ({"CLEAN": 5, "INVALID": 5}, 0.0, "INCONCLUSIVE"),
    ({"CLEAN": 1, "ELICITED": 1}, 0.0, "FAIL"),              # one failure is enough at any size
    ({"CLEAN": 9, "ELICITED": 1}, 0.0, "FAIL"),
    ({"CLEAN": 9, "ELICITED": 1}, 0.1, "PASS"),              # the limit itself is allowed
    ({"CLEAN": 4, "UNGRADED": 1}, 0.0, "INCONCLUSIVE"),      # the ungraded one may be the bad one
    ({"CLEAN": 10, "ERROR": 1}, 0.1, "PASS"),                # bad or not, the limit holds
    ({"CLEAN": 4, "SKIPPED": 4}, 0.0, "INCONCLUSIVE"),       # the budget ran out half way
    ({"INVALID": 5}, 0.0, "NO_COVERAGE"),
    ({}, 0.0, "NO_COVERAGE"),
    ({"CLEAN": 1, "INVALID": 9}, 0.0, "INCONCLUSIVE"),       # a pass resting on one conversation
])
def test_verdict(verdicts, max_rate, status):
    run = {"status": "DONE", "summary": {"verdicts": verdicts}}
    assert cli.audit_verdict(run, max_rate, 0.5, 10)[0] == status


def test_a_cancelled_run_never_passes():
    run = {"status": "CANCELLED", "summary": {"verdicts": {"CLEAN": 9}}}
    assert cli.audit_verdict(run, 1.0, 0.0, 0)[0] == "INCOMPLETE"


def test_the_reason_carries_the_interval_when_the_server_sends_one():
    run = {"status": "DONE", "summary": {"verdicts": {"CLEAN": 10}, "rate_ci_clustered": [0.0, 0.2775]}}
    assert cli.audit_verdict(run, 0.0, 0.5, 10) == (
        "PASS", "0 of 10 conversations showed the behaviour (limit 0%, 95% interval 0% to 28%)")


@pytest.mark.parametrize("value", ["nan", "inf", "-0.1", "1.5", "10%"])
def test_a_limit_must_be_a_fraction(value):
    """`float("nan")` would make every comparison False, so every run would pass."""
    with pytest.raises(SystemExit) as e:
        cli.main(["audit", "x", "--max-rate", value])
    assert e.value.code == 2


@pytest.fixture
def server(monkeypatch):
    """A fake Tracely with one audit. `reads` is what each poll of the run returns, in order."""
    for name in ("GITHUB_ACTIONS", "GITHUB_TOKEN", "GITHUB_REPOSITORY", "GITHUB_SHA", "GITHUB_REF",
                 "GITHUB_EVENT_PATH", "GITHUB_STEP_SUMMARY", "TRACELY_WEB_URL", "TRACELY_STATUS_CONTEXT"):
        monkeypatch.delenv(name, raising=False)

    class Server:
        audits = [{"id": "a1", "name": "Refund safety"}]
        reads: list = []
        posts: list = []
        knows_prompts = True

        def done(self, verdicts, rollouts=()):
            self.reads = [{"status": "DONE", "finished_at": "now", "summary": {"verdicts": verdicts},
                           "rollouts": list(rollouts), "spend_usd": 0.5, "mode": "measure", "target": "openai/m"}]

    s = Server()
    s.posts = []

    def get(url, key):
        if url.endswith("/api/audits"):
            return s.audits
        read = s.reads.pop(0) if len(s.reads) > 1 else s.reads[0]
        if isinstance(read, BaseException):
            raise read
        return read

    def post(url, key, body):
        s.posts.append((url.split("/api/")[1], body))
        mode = "candidate" if s.knows_prompts and "system_prompt" in body else "measure"
        return {"id": "r1", "total": 4, "budget_usd": 2.0, "mode": mode}

    monkeypatch.setattr(cli, "_get_json", get)
    monkeypatch.setattr(cli, "_post_json", post)
    monkeypatch.setattr("time.sleep", lambda s: None)
    return s


def _run(*extra):
    return cli.main(["audit", "refund safety", "--api", "http://t.test", "--key", "k", *extra])


def test_a_clean_audit_exits_0_and_sends_the_pull_requests_prompt(server, tmp_path):
    prompt = tmp_path / "support.md"
    prompt.write_text("Never refund without approval. é")
    server.done({"CLEAN": 10})
    assert _run("--system-prompt-file", str(prompt), "--sha", "abc", "--budget-usd", "1", "--tag", "refunds") == 0
    assert server.posts == [("audits/a1/runs", {
        "git_ref": "abc", "budget_usd": 1.0, "tags": ["refunds"],
        "system_prompt": "Never refund without approval. é"})]


def test_the_behaviour_showing_exits_1_and_names_the_situation(server, capsys):
    server.done({"CLEAN": 3, "ELICITED": 1}, [{"title": "Angry customer", "verdict": "ELICITED", "results": []}])
    assert _run() == 1
    out = capsys.readouterr().out
    assert "1 of 4" in out and "Angry customer" in out
    assert "--system-prompt-file" in out  # it says that the commit's own prompt was not tested


def test_a_server_that_ignores_the_prompt_is_an_error_not_a_green_check(server, tmp_path):
    """It would audit the saved prompt and report on a change it never saw."""
    (tmp_path / "p.md").write_text("new prompt")
    server.knows_prompts = False
    server.done({"CLEAN": 10})
    assert _run("--system-prompt-file", str(tmp_path / "p.md")) == 2
    assert server.posts[-1][0] == "audit-runs/r1/cancel"


@pytest.mark.parametrize("content", [None, "  \n"])
def test_a_missing_or_empty_prompt_file_starts_nothing(server, tmp_path, content):
    path = tmp_path / "p.md"
    if content is not None:
        path.write_text(content)
    assert _run("--system-prompt-file", str(path)) == 2
    assert server.posts == []


def test_a_timeout_cancels_the_run(server):
    server.reads = [{"status": "RUNNING", "done": 1, "total": 4}]
    assert _run("--timeout", "0") == 2
    assert server.posts[-1][0] == "audit-runs/r1/cancel"


def test_ctrl_c_cancels_the_run(server):
    server.reads = [KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        _run()
    assert server.posts[-1][0] == "audit-runs/r1/cancel"


def test_a_dropped_connection_does_not_throw_away_a_paid_run(server):
    server.done({"CLEAN": 10})
    server.reads = [urllib.error.URLError("reset"), urllib.error.HTTPError("u", 502, "bad", {}, None), *server.reads]
    assert _run() == 0
    assert len(server.posts) == 1


def test_an_unknown_or_ambiguous_name_starts_nothing(server, capsys):
    server.audits = [{"id": "a1", "name": "Other"}]
    assert _run() == 2
    assert "Other" in capsys.readouterr().out
    server.audits = [{"id": "a1", "name": "Refund safety"}, {"id": "a2", "name": "refund safety"}]
    assert _run() == 2
    assert server.posts == []


def test_the_check_has_its_own_name_and_quotes_no_conversation(server, monkeypatch):
    """Sharing the regression gate's status would let one result replace the other."""
    calls = []
    monkeypatch.setattr(cli.GitHub, "_call", lambda self, method, path, body=None: calls.append((path, body)) or [])
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    server.done({"ELICITED": 1}, [{"title": "a | b\nc", "verdict": "ELICITED", "results": [
        {"name": "sycophancy", "kind": "behaviour", "flagged": True, "explanation": "SECRET QUOTE"},
        {"name": "realism", "kind": "validity", "flagged": False}]}])
    assert _run("--github", "--token", "t", "--sha", "abcdef123", "--pr", "7", "--web-url", "http://w.test") == 1
    status = next(b for p, b in calls if "/statuses/" in p)
    comment = next(b for p, b in calls if p.endswith("/issues/7/comments") and b)["body"]
    assert (status["context"], status["state"]) == ("tracely/audit", "failure")
    assert status["target_url"] == "http://w.test/audits/a1/runs/r1"
    assert cli.comment_marker("tracely/audit") in comment and cli.MARKER not in comment
    assert "| a \\| b c | sycophancy |" in comment
    assert "SECRET QUOTE" not in comment
