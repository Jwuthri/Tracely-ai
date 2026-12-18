"""Network failures in the CI commands: an unreachable Tracely is "no verdict" (exit 2, one
line), and an unreachable GitHub never changes the verdict the gate gave. Both used to escape
as a traceback with exit 1 — which turned a PASS into a red job when only GitHub was down."""

from __future__ import annotations

import argparse
import urllib.error

from tracely_sdk import cli


def _args(**over) -> argparse.Namespace:
    base = dict(
        api="http://tracely.test", key="k", web_url="", agent="planner", entrypoint=None,
        cmd="true", live=False, lenient=False, env="ci", sha="abc", pr=None, github=False,
        no_github=True, token="", dry_run=False, status_context=cli.STATUS_CONTEXT,
        run_id=None, timeout=1, cmd_timeout=5,
    )
    base.update(over)
    return argparse.Namespace(**base)


def _refused(*a, **k):
    raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))


def test_replay_reports_an_unreachable_backend_on_the_suite_fetch(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_get_json", _refused)
    assert cli.cmd_replay(_args()) == 2
    assert "cannot reach Tracely at http://tracely.test" in capsys.readouterr().out


def test_replay_reports_an_unreachable_backend_on_the_gate(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_get_json", lambda url, key: {"cases": [{"id": "c1", "title": "t", "input": "hi"}]})
    monkeypatch.setattr(cli, "_wait_for_run_traces", lambda *a, **k: 1)
    monkeypatch.setattr(cli, "trigger_gate", _refused)
    assert cli.cmd_replay(_args()) == 2
    assert "cannot reach Tracely" in capsys.readouterr().out


def test_replay_reports_a_read_timeout_too(monkeypatch, capsys):
    """A timeout while reading the body is a bare `TimeoutError`, not a `URLError`."""

    def timed_out(*a, **k):
        raise TimeoutError("The read operation timed out")

    monkeypatch.setattr(cli, "_get_json", timed_out)
    assert cli.cmd_replay(_args()) == 2
    assert "timed out" in capsys.readouterr().out


def test_an_unreachable_github_keeps_the_gates_verdict(monkeypatch, capsys):
    monkeypatch.setattr(cli, "trigger_gate", lambda *a, **k: {
        "status": "PASS", "id": "g1", "total": 1, "passed": 1, "failed": 0, "skipped": 0,
    })
    monkeypatch.setattr(cli, "gh_context", lambda: ("o/r", "abc", 7))
    monkeypatch.setattr(cli, "render_console", lambda *a, **k: None)
    monkeypatch.setattr(cli, "render_markdown", lambda *a, **k: "body")
    monkeypatch.setattr(cli, "write_step_summary", lambda md: None)
    monkeypatch.setattr(cli.urllib.request, "urlopen", _refused)
    assert cli.cmd_gate(_args(github=True, no_github=False, token="tok")) == 0
    assert "warning: github" in capsys.readouterr().out


# ── the PR comment is found, not duplicated ───────────────────────────────────


def _github(monkeypatch, pages):
    """A GitHub whose comment list is `pages` (None = that page could not be read)."""
    calls: list[tuple[str, str, dict | None]] = []

    def fake_call(self, method, path, body=None):
        calls.append((method, path, body))
        if method == "GET":
            page = int(path.rsplit("page=", 1)[1])
            return pages[page - 1] if page <= len(pages) else []
        return {}

    monkeypatch.setattr(cli.GitHub, "_call", fake_call)
    return cli.GitHub("tok"), calls


def test_the_gate_comment_is_found_past_the_first_hundred(monkeypatch):
    page1 = [{"id": i, "body": "lgtm"} for i in range(100)]
    page2 = [{"id": 999, "body": f"old gate {cli.MARKER}"}]
    gh, calls = _github(monkeypatch, [page1, page2])
    gh.upsert_comment("o/r", 7, f"new gate {cli.MARKER}")
    writes = [(m, p) for m, p, _ in calls if m != "GET"]
    assert writes == [("PATCH", "/repos/o/r/issues/comments/999")]


def test_an_unreadable_comment_list_posts_nothing(monkeypatch, capsys):
    """Unknown is not "no prior comment": posting would add a duplicate on every run."""
    gh, calls = _github(monkeypatch, [[{"id": i, "body": "x"} for i in range(100)], None])
    gh.upsert_comment("o/r", 7, f"new gate {cli.MARKER}")
    assert [m for m, _, _ in calls if m != "GET"] == []
    assert "not posting" in capsys.readouterr().out


def test_a_pr_with_no_gate_comment_gets_one(monkeypatch):
    gh, calls = _github(monkeypatch, [[{"id": 1, "body": "hi"}]])
    gh.upsert_comment("o/r", 7, f"new gate {cli.MARKER}")
    assert [(m, p) for m, p, _ in calls if m != "GET"] == [("POST", "/repos/o/r/issues/7/comments")]


def test_a_body_cut_mid_read_or_not_json_is_also_no_verdict(monkeypatch, capsys):
    """`IncompleteRead` is an `HTTPException`, a non-JSON 200 a `ValueError`: neither is an
    `OSError`, and both used to escape as a traceback."""
    import http.client
    import json

    for exc in (http.client.IncompleteRead(b"par"), json.JSONDecodeError("Expecting value", "<html>", 0)):
        def boom(*a, _e=exc, **k):
            raise _e

        monkeypatch.setattr(cli, "_get_json", boom)
        assert cli.cmd_replay(_args()) == 2


def test_a_github_answer_that_is_not_json_keeps_the_verdict(monkeypatch, capsys):
    import io

    class _Html(io.BytesIO):
        length = 6

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(cli.urllib.request, "urlopen", lambda req, **kw: _Html(b"<html>"))
    assert cli.GitHub("tok")._call("POST", "/repos/o/r/statuses/abc", {"state": "success"}) is None
    assert "warning: github" in capsys.readouterr().out
