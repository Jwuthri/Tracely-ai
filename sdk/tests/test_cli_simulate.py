"""`tracely simulate` — polling, exit codes, and the reason text a reviewer actually reads.

No network: the two API helpers are patched. What matters here is that a non-green run blocks the
merge and says why, since that is the whole job of the command.
"""

from __future__ import annotations

import time

import pytest

from tracely_sdk import cli


# ── reason text ───────────────────────────────────────────────────────────────


def test_transport_failure_is_the_reason():
    assert "Connection refused" in cli.case_reason(
        {"turns": 1, "error": "ConnectError: Connection refused"}
    )


def test_failed_expectations_are_listed():
    reason = cli.case_reason(
        {"failed_expectations": ["turn 2: never offered a refund", "turn 3: wrong total"]}
    )
    assert "never offered a refund" in reason and "wrong total" in reason


def test_failed_evaluators_are_listed():
    """A conversation that sank on the project's own evaluators must still name them, or the PR
    comment shows a red row with no cause."""
    assert "correctness" in cli.case_reason(
        {"failed_scores": ["correctness: invented a refund policy"]}
    )


def test_a_flaky_pass_says_so_in_the_comment():
    detail = {"attempts": [{"verdict": "FAIL"}, {"verdict": "PASS"}, {"verdict": "PASS"}]}
    assert cli.case_reason(detail) == "passed 2 of 3"
    row = {"title": "Refund", "verdict": "PASS", "detail": detail}
    data = {"status": "PASS", "agent": "a", "env": "ci", "passed": 1, "failed": 0, "skipped": 0,
            "total": 1, "cases": [row]}
    assert "passed 2 of 3" in cli.render_markdown(data, "", "abc")


def test_an_unreachable_endpoint_reads_as_infrastructure():
    reason = cli.case_reason({
        "error": "HTTP 503: busy (gave up after 4 tries)", "infrastructure": True,
        "reason": "infrastructure problem, not the agent's behaviour: the conversation could not be completed",
    })
    assert reason.startswith("HTTP 503") and "infrastructure problem" in reason and "✗" not in reason


def test_regression_case_reasons_still_work():
    """The scenario branch must not have broken the replay path's diagnostics."""
    reason = cli.case_reason({"missing_tools": ["get_weather"], "tools_ok": False})
    assert "get_weather" in reason


def test_ungraded_explains_itself():
    note = cli.ungraded_note("UNGRADED", {"turns": 3})
    assert "nothing scored it" in note and "never as a pass" in note


def test_ungraded_note_is_empty_for_other_verdicts():
    assert cli.ungraded_note("FAIL", {"turns": 3}) == ""


# ── markdown ──────────────────────────────────────────────────────────────────


def _data(status="FAIL", **over):
    d = {
        "id": "g1", "agent": "planner", "env": "ci", "status": status,
        "passed": 0, "failed": 1, "skipped": 0, "total": 1,
        "cases": [{
            "title": "Refund flow", "verdict": "FAIL", "scenario_id": "sc1",
            "candidate_trace_id": "conv123",
            "detail": {"turns": 3, "failed_expectations": ["turn 2: no refund offered"]},
        }],
    }
    d.update(over)
    return d


def test_markdown_links_the_conversation():
    """A reviewer should be able to read what was actually said, not just take the verdict's
    word for it."""
    md = cli.render_markdown(_data(), "https://tracely.test", "abc1234")
    assert "https://tracely.test/sessions/conv123" in md
    assert "no refund offered" in md


def test_markdown_does_not_link_a_replayed_case():
    """Only emulated conversations have a thread to open; a regression case must not get a
    /sessions link built from its candidate trace."""
    data = _data()
    data["cases"][0].pop("scenario_id")
    md = cli.render_markdown(data, "https://tracely.test", "abc1234")
    assert "/sessions/" not in md


def test_console_render_does_not_crash_on_an_ungraded_case(capsys):
    data = _data(status="NO_COVERAGE")
    data["cases"][0]["verdict"] = "UNGRADED"
    cli.render_console(data, "abc1234")
    out = capsys.readouterr().out
    assert "UNGRADED" in out and "NO COVERAGE" in out


# ── polling + exit codes ──────────────────────────────────────────────────────


def _args(**over):
    import argparse

    base = dict(
        agent="planner", agents=None, all_agents=False, env="ci", api="http://api.test", key="k",
        web_url="", pr=None, sha="deadbeef", github=False, no_github=True, token="",
        dry_run=True, min_pass_rate=None, max_score_drop=None, timeout=30,
        status_context="tracely/regression-gate",
    )
    base.update(over)
    return argparse.Namespace(**base)


def test_poll_returns_once_the_gate_finishes(monkeypatch):
    calls = {"n": 0}

    def fake_get(url, key):
        calls["n"] += 1
        return {"id": "g1", "finished_at": None} if calls["n"] < 2 else {"id": "g1", "finished_at": "now"}

    # `poll_gate` imports time locally, so patch the module itself.
    monkeypatch.setattr(cli, "_get_json", fake_get)
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    assert cli.poll_gate("http://api.test", "k", "g1", timeout=30, quiet=True)["finished_at"]
    assert calls["n"] == 2


def test_poll_raises_rather_than_reporting_green(monkeypatch):
    """A gate that never finished is not a pass. Timing out has to surface, not fall through."""
    monkeypatch.setattr(cli, "_get_json", lambda url, key: {"id": "g1", "finished_at": None})
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    with pytest.raises(cli.GateTimeout):
        cli.poll_gate("http://api.test", "k", "g1", timeout=0, quiet=True)


def test_poll_reads_a_finished_gate_even_with_no_budget_left(monkeypatch):
    """`simulate --all` shares one deadline: a later agent gets `timeout=0` for a gate that
    finished while the earlier ones were polled. It must read it, not report a timeout."""
    monkeypatch.setattr(cli, "_get_json", lambda url, key: {"id": "g1", "finished_at": "now"})
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    assert cli.poll_gate("http://api.test", "k", "g1", timeout=0, quiet=True)["finished_at"]


@pytest.mark.parametrize(
    "status,code",
    # 1 = the gate said no · 2 = we never got a verdict (a server-side ERROR is an infra
    # failure, not a red suite — same bucket as timeout/unreachable, per the module docstring).
    [("PASS", 0), ("FAIL", 1), ("NO_COVERAGE", 1), ("INCONCLUSIVE", 2), ("ERROR", 2)],
)
def test_exit_code_blocks_the_merge_on_anything_but_pass(monkeypatch, status, code):
    monkeypatch.setattr(cli, "start_simulation", lambda *a, **k: {"id": "g1"})
    monkeypatch.setattr(cli, "poll_gate", lambda *a, **k: _data(status=status))
    monkeypatch.setattr(cli, "gh_context", lambda: ("", "", None))

    assert cli.cmd_simulate(_args()) == code


def test_a_timeout_exits_non_zero(monkeypatch):
    monkeypatch.setattr(cli, "start_simulation", lambda *a, **k: {"id": "g1"})

    def boom(*a, **k):
        raise cli.GateTimeout("gate g1 did not finish within 30s")

    monkeypatch.setattr(cli, "poll_gate", boom)
    monkeypatch.setattr(cli, "gh_context", lambda: ("", "", None))

    assert cli.cmd_simulate(_args()) == 2


def test_missing_agent_is_a_usage_error(monkeypatch):
    monkeypatch.delenv("TRACELY_AGENT", raising=False)
    assert cli.cmd_simulate(_args(agent=None)) == 2


# ── choosing which agents to gate ────────────────────────────────────────────


def test_agents_can_be_repeated_or_comma_separated(monkeypatch):
    monkeypatch.delenv("TRACELY_AGENT", raising=False)
    assert cli.agent_list(_args(agent=None, agents=["a", "b,c"])) == ["a", "b", "c"]


def test_the_same_agent_is_never_gated_twice(monkeypatch):
    """Positional plus --agent naming the same slug must not start two runs for it."""
    monkeypatch.delenv("TRACELY_AGENT", raising=False)
    assert cli.agent_list(_args(agent="planner", agents=["planner", "support"])) == [
        "planner", "support"
    ]


def test_discover_skips_agents_whose_scenarios_are_all_disabled(monkeypatch):
    """A disabled suite has nothing to run — gating it would report NO_COVERAGE and block the PR
    for a test nobody wrote."""
    monkeypatch.setattr(cli, "_get_json", lambda url, key: [
        {"agent": "planner", "enabled": True},
        {"agent": "planner", "enabled": True},   # deduped
        {"agent": "muted", "enabled": False},
        {"agent": "support", "enabled": True},
    ])
    assert cli.discover_agents("http://api.test", "k") == ["planner", "support"]


def test_all_with_nothing_to_run_is_an_error_not_a_pass(monkeypatch):
    monkeypatch.delenv("TRACELY_AGENT", raising=False)
    monkeypatch.setattr(cli, "_get_json", lambda url, key: [])
    assert cli.cmd_simulate(_args(agent=None, all_agents=True)) == 2


def test_all_gates_every_discovered_agent(monkeypatch):
    monkeypatch.delenv("TRACELY_AGENT", raising=False)
    monkeypatch.setattr(cli, "discover_agents", lambda api, key: ["planner", "support"])
    started = []
    monkeypatch.setattr(
        cli, "start_simulation",
        lambda api, key, agent, *a, **k: started.append(agent) or {"id": f"g-{agent}"},
    )
    monkeypatch.setattr(cli, "poll_gate", lambda api, key, gid, *a, **k: _data(status="PASS"))
    monkeypatch.setattr(cli, "gh_context", lambda: ("", "", None))

    assert cli.cmd_simulate(_args(agent=None, all_agents=True)) == 0
    assert started == ["planner", "support"]


def test_all_overrides_an_ambient_tracely_agent(monkeypatch):
    """CI envs routinely export TRACELY_AGENT. `--all` must still gate every agent — silently
    shrinking to the env var's one agent exits 0 having tested a fraction of the suite."""
    monkeypatch.setenv("TRACELY_AGENT", "planner")
    monkeypatch.setattr(cli, "discover_agents", lambda api, key: ["planner", "support"])
    started = []
    monkeypatch.setattr(
        cli, "start_simulation",
        lambda api, key, agent, *a, **k: started.append(agent) or {"id": f"g-{agent}"},
    )
    monkeypatch.setattr(cli, "poll_gate", lambda api, key, gid, *a, **k: _data(status="PASS"))
    monkeypatch.setattr(cli, "gh_context", lambda: ("", "", None))

    assert cli.cmd_simulate(_args(agent=None, all_agents=True)) == 0
    assert started == ["planner", "support"]


def test_one_red_agent_blocks_the_whole_run(monkeypatch):
    """The merge gate is the worst result across agents — a green one must never mask a red one."""
    monkeypatch.delenv("TRACELY_AGENT", raising=False)
    verdicts = iter(["PASS", "FAIL"])
    monkeypatch.setattr(cli, "start_simulation", lambda *a, **k: {"id": "g1"})
    monkeypatch.setattr(cli, "poll_gate", lambda *a, **k: _data(status=next(verdicts)))
    monkeypatch.setattr(cli, "gh_context", lambda: ("", "", None))

    assert cli.cmd_simulate(_args(agent=None, agents=["good", "bad"])) == 1


def test_a_timed_out_agent_does_not_abandon_the_others(monkeypatch):
    """One agent hanging must still leave the rest reported — and must still block."""
    monkeypatch.delenv("TRACELY_AGENT", raising=False)
    polled = []

    def poll(api, key, gate_id, timeout, **k):
        polled.append(gate_id)
        if gate_id == "g-slow":
            raise cli.GateTimeout("nope")
        return _data(status="PASS")

    monkeypatch.setattr(
        cli, "start_simulation", lambda api, key, agent, *a, **k: {"id": f"g-{agent}"}
    )
    monkeypatch.setattr(cli, "poll_gate", poll)
    monkeypatch.setattr(cli, "gh_context", lambda: ("", "", None))

    assert cli.cmd_simulate(_args(agent=None, agents=["slow", "quick"])) == 2
    assert polled == ["g-slow", "g-quick"]


def test_one_comment_covers_every_agent():
    """GitHub keys our comment by a hidden marker, so N comments would overwrite each other —
    a red agent could vanish behind a green one that finished later."""
    md = cli.render_markdown_all(
        [_data(status="PASS", agent="planner"), _data(status="FAIL", agent="support")],
        "https://tracely.test", "abc1234",
    )
    assert md.count(cli.MARKER) == 1
    assert "planner" in md and "support" in md
    assert "**FAIL**" in md  # the headline is the worst agent, not the first


def test_single_agent_markdown_is_unchanged():
    one = _data()
    assert cli.render_markdown_all([one], "https://tracely.test", "abc1234") == cli.render_markdown(
        one, "https://tracely.test", "abc1234"
    )


def test_min_pass_rate_is_forwarded(monkeypatch):
    sent = {}
    monkeypatch.setattr(
        cli, "start_simulation",
        lambda api, key, agent, env, ref, pr, mpr=None, msd=None: sent.update(rate=mpr, drop=msd)
        or {"id": "g1"},
    )
    monkeypatch.setattr(cli, "poll_gate", lambda *a, **k: _data(status="PASS"))
    monkeypatch.setattr(cli, "gh_context", lambda: ("", "", None))

    cli.cmd_simulate(_args(min_pass_rate=0.9, max_score_drop=0.1))
    assert sent == {"rate": 0.9, "drop": 0.1}


def test_conn_treats_empty_env_as_unset(monkeypatch):
    """An unset GitHub secret arrives as TRACELY_API="" — the default must still apply."""
    from argparse import Namespace

    from tracely_sdk.cli import _conn

    monkeypatch.setenv("TRACELY_API", "")
    monkeypatch.setenv("TRACELY_KEY", "")
    args = Namespace(api=None, key=None, web_url=None, agent="planner")
    api, key, _, agent = _conn(args)
    assert api == "http://localhost:8000"
    assert key == "tracely_dev_key"
    assert agent == "planner"


def test_auth_hint_separates_a_missing_key_from_a_stale_one():
    """A 401 is `invalid ingest key` either way, and the two causes need opposite fixes: set the
    secret, or refresh it. Getting this wrong cost a real CI session — the log read like the key
    was bad when the gate had simply never been given one."""
    from tracely_sdk.cli import DEV_KEY, _auth_hint

    missing = _auth_hint("https://api.example.com", DEV_KEY)
    assert "unset" in missing
    assert "https://api.example.com" in missing

    stale = _auth_hint("https://api.example.com", "tk_rotated")
    assert "rotated" in stale
    assert "unset" not in stale, "a key that IS set must not be reported as missing"


# ── GitHub API timeout ──────────────────────────────────────────────────────


def test_github_call_passes_the_socket_timeout(monkeypatch):
    """Without a timeout a hung GitHub connection hangs the CI job forever with no output
    and no exit code (issue #90) — every `GitHub._call` must carry `_HTTP_TIMEOUT_S`."""
    import io

    calls = {}

    class _Resp(io.BytesIO):
        length = 2

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, **kw):
        calls.update(kw)
        return _Resp(b"{}")

    monkeypatch.setattr(cli.urllib.request, "urlopen", fake_urlopen)

    assert cli.GitHub("tok")._call("POST", "/repos/o/r/statuses/abc", {"state": "success"}) == {}
    assert calls.get("timeout") == cli._HTTP_TIMEOUT_S == 60


# ── matrix jobs: one status context each ──────────────────────────────────────


def _posted(monkeypatch, context):
    """What `post_pr_check` sends GitHub for one run, by (method, path) → body."""
    import argparse

    from tracely_sdk import cli

    calls: list[tuple[str, str, dict | None]] = []

    def fake_call(self, method, path, body=None):
        calls.append((method, path, body))
        return []  # no prior comments

    monkeypatch.setattr(cli.GitHub, "_call", fake_call)
    args = argparse.Namespace(
        token="t", github=True, no_github=False, dry_run=False, status_context=context
    )
    data = {"status": "FAIL", "passed": 0, "failed": 1, "skipped": 0, "agent": "planner",
            "env": "ci", "cases": []}
    cli.post_pr_check(args, [data], "", "o/r", "deadbeef", 7)
    return calls


def test_the_default_status_context_is_unchanged(monkeypatch):
    """Customers mark `tracely/regression-gate` as a required check: renaming it would leave
    their merges waiting on a check that never reports."""
    from tracely_sdk import cli

    calls = _posted(monkeypatch, cli.STATUS_CONTEXT)
    status = next(b for m, p, b in calls if p.endswith("/statuses/deadbeef"))
    comment = next(b for m, p, b in calls if m == "POST" and p.endswith("/issues/7/comments"))
    assert status["context"] == "tracely/regression-gate"
    assert comment["body"].startswith("<!-- tracely-gate -->")


def test_each_matrix_job_keeps_its_own_status_and_comment(monkeypatch):
    """Two CLI runs on one commit used to post the same context and edit the same comment, so the
    last job to finish replaced a red result with a green one."""
    from tracely_sdk import cli

    a = _posted(monkeypatch, "tracely/simulate/planner")
    b = _posted(monkeypatch, "tracely/simulate/support")
    ctx = lambda calls: next(b["context"] for m, p, b in calls if p.endswith("/statuses/deadbeef"))  # noqa: E731
    body = lambda calls: next(b["body"] for m, p, b in calls if m == "POST" and "/comments" in p)  # noqa: E731
    assert ctx(a) == "tracely/simulate/planner" and ctx(b) == "tracely/simulate/support"
    assert cli.comment_marker("tracely/simulate/planner") in body(a)
    assert cli.comment_marker("tracely/simulate/planner") not in body(b)
    assert cli.MARKER not in body(a)  # nor does it take over the default comment
    assert "`tracely/simulate/planner` as a **required status check**" in body(a)


def test_status_context_flag_parses_and_refuses_a_comment_breaker(monkeypatch):
    import pytest

    from tracely_sdk import cli

    seen = {}
    monkeypatch.setattr(cli, "cmd_simulate", lambda args: seen.setdefault("ctx", args.status_context) and 0)
    cli.main(["simulate", "planner", "--status-context", "tracely/simulate/planner"])
    assert seen["ctx"] == "tracely/simulate/planner"
    with pytest.raises(SystemExit):
        cli.main(["simulate", "planner", "--status-context", "x -->"])


def test_a_bad_status_context_from_the_env_is_a_usage_error(monkeypatch, capsys):
    import pytest

    from tracely_sdk import cli

    monkeypatch.setenv("TRACELY_STATUS_CONTEXT", "x -->")
    with pytest.raises(SystemExit) as e:
        cli.main(["simulate", "planner"])
    assert e.value.code == 2 and "--status-context" in capsys.readouterr().err


def test_inconclusive_github_check_blocks_and_reports_coverage(monkeypatch, capsys):
    data = _data("INCONCLUSIVE", id="", warnings=["score drop not checked: safety errored"])
    data["cases"][0]["detail"] = {"score_comparison": {
        "expected": 3, "compared": 1, "errored": ["safety"], "missing": ["quality"],
    }}
    monkeypatch.setattr(cli.GitHub, "commit_status", lambda self, repo, sha, state, *rest:
                        states.append(state) or True)
    states = []
    cli.post_pr_check(_args(github=True, no_github=False, token="test"), [data], "", "o/r", "abc", None)
    assert states == ["failure"]
    cli.render_console(data, "abc")
    md = cli.render_markdown(data, "", "abc")
    for report in (capsys.readouterr().out, md):
        assert "1/3 scores compared" in report and "missing: quality" in report
        assert "errored: safety" in report and "Merge blocked" in report
        assert "non-blocking" not in report
    assert cli.worst_status([data, {"status": "FAIL"}]) == "FAIL"


# ── --endpoint-url and the commit check ──────────────────────────────────────

PREVIEW = "https://pr-7.acme.dev/chat"


def _simulate(monkeypatch, reply=None, **over):
    sent: list[dict] = []
    finished = _data(status="PASS", finished_at="now", endpoint_url=PREVIEW)
    monkeypatch.setattr(cli, "_post_json", lambda url, key, body: sent.append(body) or {"id": "g1", **(reply or {})})
    monkeypatch.setattr(cli, "_get_json", lambda url, key: finished)
    monkeypatch.setattr(cli, "gh_context", lambda: ("", "", None))
    return cli.cmd_simulate(_args(**over)), sent


def test_endpoint_url_is_sent_for_this_run(monkeypatch, capsys):
    code, sent = _simulate(monkeypatch, {"endpoint_url": PREVIEW}, endpoint_url=PREVIEW)
    assert code == 0 and sent[0]["endpoint_url"] == PREVIEW
    assert PREVIEW in capsys.readouterr().out


def test_a_server_that_ignores_endpoint_url_is_not_green(monkeypatch):
    """An older server would test the saved endpoint and pass."""
    assert _simulate(monkeypatch, {}, endpoint_url=PREVIEW)[0] == 2


@pytest.mark.parametrize("over", [{"endpoint_url": " "}, {"endpoint_url": PREVIEW, "agent": "a,b"}])
def test_endpoint_url_needs_a_value_and_one_agent(monkeypatch, over):
    code, sent = _simulate(monkeypatch, **over)
    assert code == 2 and not sent


@pytest.mark.parametrize("check,said", [
    ("VERIFIED", "Commit verified"), ("UNVERIFIED", "Commit not verified"),
    ("MISMATCH", "Wrong commit"), ("", None),
])
def test_the_comment_says_whether_the_commit_was_verified(check, said):
    data = _data(status="PASS", revision_check=check, served_revision="f" * 40)
    md = cli.render_markdown(data, "", "abc1234")
    assert (said in md) if said else ("ommit" not in md.split("|")[0])
