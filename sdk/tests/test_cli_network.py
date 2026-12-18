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
