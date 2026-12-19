"""Network failures in the CI commands: an unreachable Tracely is "no verdict" (exit 2, one
line), and an unreachable GitHub never changes the verdict the gate gave. Both used to escape
as a traceback with exit 1 — which turned a PASS into a red job when only GitHub was down."""

from __future__ import annotations

import argparse
import http.client
import io
import json
import urllib.error
import urllib.request
from collections.abc import Callable

import pytest

from tracely_sdk import cli


def _args(**over) -> argparse.Namespace:
    base = dict(
        api="http://tracely.test", key="k", web_url="", agent="planner", entrypoint=None,
        cmd="true", live=False, lenient=False, env="ci", sha="abc", pr=None, github=False,
        no_github=True, token="", dry_run=False, status_context=cli.STATUS_CONTEXT,
        run_id=None, timeout=1, cmd_timeout=5, agents=None, all_agents=False,
        min_pass_rate=None, max_score_drop=None,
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
    for exc in (http.client.IncompleteRead(b"par"), json.JSONDecodeError("Expecting value", "<html>", 0)):
        def boom(*a, _e=exc, **k):
            raise _e

        monkeypatch.setattr(cli, "_get_json", boom)
        assert cli.cmd_replay(_args()) == 2


def test_a_github_answer_that_is_not_json_keeps_the_verdict(monkeypatch, capsys):
    class _Html(io.BytesIO):
        length = 6

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(cli.urllib.request, "urlopen", lambda req, **kw: _Html(b"<html>"))
    assert cli.GitHub("tok")._call("POST", "/repos/o/r/statuses/abc", {"state": "success"}) is None
    assert "warning: github" in capsys.readouterr().out


# ── gate and simulate: every network failure is "no verdict" ──────────────────


class _CutBody(io.RawIOBase):
    """A response whose body is cut mid-read."""

    def read(self, *a: object) -> bytes:
        raise http.client.IncompleteRead(b"par")


def _timed_out(*a: object, **k: object) -> None:
    raise TimeoutError("The read operation timed out")


def _http_503(body: Callable[[], object]) -> Callable[..., None]:
    """`urlopen` answering 503, with a fresh `body()` as the error body's file on each call."""

    def urlopen(req: urllib.request.Request, **k: object) -> None:
        raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", None, body())

    return urlopen


# What `urlopen` does for the failing request, and what the output must name.
_FAILURES = {
    "refused": (_refused, "Connection refused"),
    "read timeout": (_timed_out, "timed out"),
    "cut body": (lambda req, **k: _CutBody(), "IncompleteRead"),
    "not json": (lambda req, **k: io.BytesIO(b"<html>"), "Expecting value"),
    "http 503": (_http_503(lambda: io.BytesIO(b"down")), "503"),
    "http 503, error body cut": (_http_503(_CutBody), "503"),
    "http 503, error body not utf-8": (_http_503(lambda: io.BytesIO(b"\xff\xfe")), "503"),
}


def _gate_json(status: str) -> bytes:
    return json.dumps({
        "id": "g1", "agent": "planner", "env": "ci", "status": status, "finished_at": "now",
        "passed": int(status == "PASS"), "failed": int(status == "FAIL"), "skipped": 0,
        "total": 1, "cases": [],
    }).encode()


def _api(monkeypatch: pytest.MonkeyPatch, failing: str | None, kind: str, status: str) -> None:
    """A Tracely API where requests to a path ending in `failing` fail as `kind`; every other
    request answers like a healthy backend whose gate finished with `status`."""
    fail = _FAILURES[kind][0]
    answers = {
        "/api/scenarios": json.dumps([{"agent": "planner", "enabled": True}]).encode(),
        "/api/gate/simulate": json.dumps({"id": "g1"}).encode(),
        "/api/gates/g1": _gate_json(status),
        "/api/gate": _gate_json(status),
    }

    def urlopen(req: urllib.request.Request, **k: object) -> object:
        path = req.full_url.removeprefix("http://tracely.test")
        if failing and path.endswith(failing):
            return fail(req, **k)
        return io.BytesIO(answers[path])

    monkeypatch.setattr(cli.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(cli, "gh_context", lambda: ("", "", None))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)


@pytest.mark.parametrize("kind", list(_FAILURES))
def test_gate_reports_a_network_failure_as_one_line_and_no_verdict(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    _api(monkeypatch, "/api/gate", kind, "PASS")
    assert cli.cmd_gate(_args()) == 2
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and out.startswith("gate error: ")
    assert _FAILURES[kind][1] in out


@pytest.mark.parametrize(
    "stage,said",
    [
        ("/api/scenarios", "simulate error: cannot list scenarios"),
        # The agent's errored gate shows the failure as its warning line.
        ("/api/gate/simulate", "⚠️"),
        ("/api/gates/g1", "could not read gate g1"),
    ],
)
@pytest.mark.parametrize("kind", list(_FAILURES))
def test_simulate_reports_a_network_failure_at_every_stage_as_no_verdict(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    kind: str,
    stage: str,
    said: str,
) -> None:
    """Listing scenarios, starting the gate and polling it: a failure at any of them is reported
    once, naming what went wrong, and exits 2 rather than escaping as a traceback (exit 1)."""
    _api(monkeypatch, stage, kind, "PASS")
    assert cli.cmd_simulate(_args(agent=None, all_agents=True)) == 2
    out = capsys.readouterr().out
    lines = [line for line in out.splitlines() if said in line]
    assert len(lines) == 1 and _FAILURES[kind][1] in lines[0]


def test_a_read_timeout_while_polling_is_not_reported_as_a_slow_gate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _api(monkeypatch, "/api/gates/g1", "read timeout", "PASS")
    assert cli.cmd_simulate(_args(timeout=30)) == 2
    assert "did not finish" not in capsys.readouterr().out


def test_replay_reports_an_unreadable_http_error_body_as_no_verdict(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli.urllib.request, "urlopen", _http_503(_CutBody))
    assert cli.cmd_replay(_args()) == 2
    assert capsys.readouterr().out.startswith("replay error: 503 (error body unreadable: ")


def test_an_unreadable_github_error_body_keeps_the_verdict(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli.urllib.request, "urlopen", _http_503(_CutBody))
    assert cli.GitHub("tok")._call("POST", "/repos/o/r/statuses/abc", {"state": "success"}) is None
    assert "-> 503: (error body unreadable: IncompleteRead" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["gate", "simulate"])
def test_a_fail_verdict_still_exits_1(monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    _api(monkeypatch, None, "refused", "FAIL")
    run = cli.cmd_gate if command == "gate" else cli.cmd_simulate
    assert run(_args()) == 1


# ── the last line says what reached GitHub ────────────────────────────────────


@pytest.mark.parametrize(
    "comments,status_ok,comment_ok,last",
    [
        ([], True, True, "posted gate status and comment to o/r PR #7"),
        (None, True, True, "posted gate status to o/r"),
        ([], False, True, "posted gate comment to o/r PR #7"),
        ([], True, False, "posted gate status to o/r"),
        (None, False, True, "warning: no gate check was posted to o/r"),
    ],
)
def test_the_posted_line_names_only_what_github_accepted(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    comments: list[dict] | None,
    status_ok: bool,
    comment_ok: bool,
    last: str,
) -> None:
    """`None` comments = the comment list could not be read; a False flag = that write failed."""

    def fake_call(self: cli.GitHub, method: str, path: str, body: dict | None = None) -> object:
        if method == "GET":
            return comments
        ok = status_ok if "/statuses/" in path else comment_ok
        return {} if ok else None

    monkeypatch.setattr(cli.GitHub, "_call", fake_call)
    args = argparse.Namespace(
        token="t", github=True, no_github=False, dry_run=False, status_context=cli.STATUS_CONTEXT
    )
    data = {"status": "PASS", "passed": 1, "failed": 0, "skipped": 0, "agent": "planner",
            "env": "ci", "cases": []}
    cli.post_pr_check(args, [data], "", "o/r", "deadbeef", 7)
    assert capsys.readouterr().out.splitlines()[-1] == last
