"""`tracely` CLI — the CI/CD gate.

Turn an agent's test suite into a real pull-request check. Four ways in:

    tracely gate --agent planner       # gate on traces CI already emitted (tracely.env=ci)
    tracely replay --agent planner …   # re-run promoted cases through your code, then gate
    tracely simulate --agent planner   # drive the agent's scenarios against its HTTP endpoint
    tracely audit "Refund safety"      # let an attacker model probe the agent's prompt

`simulate` needs no agent code in CI at all — Tracely calls the endpoint you registered and
drives each scenario as a multi-turn conversation, so this works for a TypeScript or Go service
just as well as a Python one.

Exits 0 on PASS, 1 on FAIL, 2 on error — so it blocks a merge on its own. Inside a
GitHub Actions run (or with --github) it also posts a commit status + a PR comment,
linking to a PUBLIC, login-free page for that gate run so every reviewer can read the
verdict (falling back to the authed gate page if a link can't be minted). Stdlib only,
so it installs with the SDK and runs anywhere CI does.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.request

from tracely_sdk.export import download_export

MARKER = "<!-- tracely-gate -->"
STATUS_CONTEXT = "tracely/regression-gate"


def comment_marker(context: str = STATUS_CONTEXT) -> str:
    """The hidden marker our PR comment is found by. GitHub keys the commit status by context, so
    a run with its own `--status-context` (one job of a CI matrix) gets its own comment as well;
    the default context keeps the marker it always had, so existing comments are still updated."""
    return MARKER if context == STATUS_CONTEXT else f"<!-- tracely-gate:{context} -->"


def status_context(value: str) -> str:
    """argparse type for `--status-context`: a name GitHub shows as the check, and that sits
    inside an HTML comment as the marker, so it may not end that comment early."""
    value = value.strip()
    if not value or "--" in value or len(value) > 200:
        raise argparse.ArgumentTypeError("a non-empty name of at most 200 characters, without '--'")
    return value
ICON = {
    "PASS": "✓", "FAIL": "✗", "ERROR": "✗", "SKIP": "–",
    "NO_COVERAGE": "⚠", "UNGRADED": "⚠", "INCOMPLETE": "⚠", "INCONCLUSIVE": "⚠",
}
EMOJI = {
    "PASS": "✅",
    "FAIL": "❌",
    "ERROR": "❌",
    "SKIP": "⏭️",
    "NO_COVERAGE": "⚠️",
    "UNGRADED": "⚠️",
    "INCOMPLETE": "⚠️",
    "INCONCLUSIVE": "⚠️",
}


# ── Tracely API ──────────────────────────────────────────────────────────────


# Per-request socket timeout. Without one, a single hung connection ignores the polling
# budget entirely (that budget is only checked *between* requests) and the CI job hangs
# forever with no output and no exit code.
_HTTP_TIMEOUT_S = 60

# What a request can fail with besides an HTTP status (`HTTPError`, caught first where its body
# matters): `OSError` covers `URLError`, a refused connection and a read timeout (a bare
# `TimeoutError`); `HTTPException` a connection dropped mid-body (`IncompleteRead`); `ValueError`
# a 200 that is not JSON (`TRACELY_API` pointed at the web UI, a proxy's error page).
_NETWORK_ERRORS = (OSError, http.client.HTTPException, ValueError)


def _error_body(e: urllib.error.HTTPError, limit: int) -> str:
    """The start of an HTTP error's body, for a one-line error message.

    Reading the body is network I/O too: when it stalls or is cut, the message says so instead
    of the failure escaping the `except HTTPError` clause. Bytes that are not UTF-8 are replaced.
    """
    try:
        return e.read().decode(errors="replace")[:limit]
    except _NETWORK_ERRORS as read_error:
        return f"(error body unreadable: {read_error!r})"


def _get_json(url: str, key: str):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
    return json.load(urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT_S))


def _post_json(url: str, key: str, body: dict):
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "content-type": "application/json"},
    )
    return json.load(urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT_S))


def trigger_gate(
    api: str,
    key: str,
    agent: str,
    env: str,
    git_ref: str,
    pr: int | None,
    candidates: dict[str, str] | None = None,
    *,
    run_id: str | None = None,
    failed: dict[str, str] | None = None,
    execution_mode: str | None = None,
    case_ids: list[str] | None = None,
) -> dict:
    """POST /api/gate. `run_id` scopes candidate pairing to THIS execution (traces stamped
    `tracely.replay.run_id`), `failed` names cases whose command did not complete so no stale
    trace can rescue them, `execution_mode` is recorded on the run as what actually ran."""
    body: dict = {"agent": agent, "env": env, "git_ref": git_ref, "pr_number": pr}
    if run_id:
        body["run_id"] = run_id
    if failed:
        body["failed"] = failed
    if execution_mode:
        body["execution_mode"] = execution_mode
    if case_ids is not None:
        body["case_ids"] = case_ids
    if candidates:
        body["candidates"] = candidates  # explicit case_id -> trace_id pairing from replay
    return _post_json(f"{api.rstrip('/')}/api/gate", key, body)


def case_reason(detail: dict) -> str:
    """A short, human reason for a non-PASS case from the gate's detail payload.

    Covers both kinds of case: a replayed regression case (tool sequence / errors / quality) and
    an emulated conversation (transport error, failed expectations, failed evaluators).
    """
    d = detail or {}
    bits: list[str] = []
    attempts = d.get("attempts") or []
    if attempts:  # failed once and was run again: said on a pass too, or the flake stays hidden
        passed = sum(a.get("verdict") == "PASS" for a in attempts)
        bits.append(f"passed {passed} of {len(attempts)}")
    # ── the structured contract (W2): an execution problem or an unavailable required check ──
    if (d.get("execution") or {}).get("problem"):
        bits.append(str(d["execution"]["problem"]))
    for c in d.get("checks") or []:
        if c.get("status") == "UNAVAILABLE" and c.get("required"):
            bits.append(
                str(c.get("reason"))  # says it all: "answered from the recording: … not tested"
                if c.get("name") == "recording"
                else f"unavailable: {c.get('name')} — {c.get('reason')}"
            )
    execution = d.get("execution") or {}
    if execution.get("diverged") and not execution.get("untested"):  # noted, not blocking
        names = ", ".join(dict.fromkeys(execution["diverged"]))
        bits.append(f"answered from the recording despite a changed input: {names}")
    # ── emulated conversation ────────────────────────────────────────────────
    if d.get("error"):  # the endpoint never answered — that IS the failure
        bits.append(str(d["error"]))
    bits += [f"✗ {f}" for f in (d.get("failed_expectations") or [])]
    bits += [f"? {f}" for f in (d.get("unchecked_expectations") or [])]
    comparison = d.get("score_comparison") or {}
    if comparison.get("expected"):
        bits.append(f"{comparison['compared']}/{comparison['expected']} scores compared")
    elif comparison:
        bits.append("no comparable baseline")
    for key, label in (("missing", "missing"), ("errored", "errored")):
        if comparison.get(key):
            bits.append(f"{label}: " + ", ".join(comparison[key]))
    bits += [f"✗ {f}" for f in (d.get("failed_scores") or [])]
    # ── replayed regression case ─────────────────────────────────────────────
    if d.get("missing_tools"):
        bits.append("missing tools: " + ", ".join(d["missing_tools"]))
    if d.get("run_errors"):  # run-outcome assertion: the agent itself failed
        bits.append("run failed: " + ", ".join(d["run_errors"]))
    elif d.get("allow_tool_errors") and d.get("tool_errors"):  # tolerated (the agent handled it)
        bits.append("tool errored (handled): " + ", ".join(d["tool_errors"]))
    elif d.get("erroring_steps"):
        bits.append("errors: " + ", ".join(d["erroring_steps"]))
    if not d.get("tools_ok", True) and not d.get("missing_tools"):
        bits.append(f"tool sequence mismatch (mode={d.get('match_mode', '')})")
    if d.get("quality_pass") is False:  # judge-in-the-gate: the replayed answer is still bad
        q = "answer quality below bar"
        if d.get("quality_reason"):
            q += f": {d['quality_reason']}"
        bits.append(q)
    if d.get("reason"):  # SKIP carries a plain reason
        bits.append(str(d["reason"]))
    return "; ".join(bits)


def ungraded_note(verdict: str, detail: dict) -> str:
    """UNGRADED has no failing score to point at — it means nothing graded the conversation at
    all, which counts against the pass rate. Say so explicitly or the row reads as unexplained."""
    if verdict != "UNGRADED":
        return ""
    turns = (detail or {}).get("turns")
    return (
        f"ran {turns} turn(s) but nothing scored it — no evaluator matched, or the judge was "
        "unavailable. Counts against the pass rate, never as a pass."
        if turns
        else "nothing scored this conversation"
    )


# ── console + markdown rendering ─────────────────────────────────────────────


def target_notes(data: dict, sha: str) -> list[str]:
    """What a simulated gate ran against: the URL, when CI chose one, and whether the agent
    confirmed it runs this commit. Empty for other gates and for an older server."""
    notes = []
    if data.get("endpoint_url"):
        notes.append(f"Endpoint for this run: `{data['endpoint_url']}`")
    check, served = data.get("revision_check"), (data.get("served_revision") or "")[:12]
    ref = (data.get("git_ref") or sha)[:12]
    if check == "VERIFIED":
        notes.append(f"✅ Commit verified: the endpoint runs `{served}`.")
    elif check == "MISMATCH":
        notes.append(f"🔴 **Wrong commit.** The endpoint runs `{served}`, not `{ref}`.")
    elif check == "UNVERIFIED":
        notes.append(
            "⚠️ **Commit not verified.** The endpoint did not confirm that it runs "
            f"`{ref}`, so this result may be about other code. Send the commit in the "
            "`x-tracely-revision` response header to check it."
        )
    return notes


def render_console(data: dict, sha: str) -> None:
    print(f"\nTracely gate · agent={data.get('agent')} · env={data.get('env')} · {sha[:8]}")
    print(f"  {data['passed']} passed · {data['failed']} failed · {data['skipped']} skipped\n")
    for c in data.get("cases", []):
        reason = case_reason(c.get("detail") or {}) or ungraded_note(
            c["verdict"], c.get("detail") or {}
        )
        extra = f"  ({reason})" if reason else ""
        print(f"  {ICON.get(c['verdict'], '?')} {c['verdict']:<11} {c['title']}{extra}")
    for note in target_notes(data, sha):
        print("  " + note.replace("**", "").replace("`", ""))
    for w in data.get("warnings") or []:
        print(f"  ⚠️  {w}")
    if data["status"] == "NO_COVERAGE":
        print(
            f"\n  ⚠ NO COVERAGE — 0 of {data.get('total', 0)} case(s) were actually graded. "
            "Either CI emitted no trace matching a promoted case, or every conversation ran "
            "ungraded. Treated as a failure (a gate that tests nothing must not pass)."
        )
    if data["status"] == "INCONCLUSIVE":
        print("  ⚠ INCONCLUSIVE — required evaluation evidence is missing. Merge blocked.")
    if data["status"] == "INCOMPLETE":
        print(
            f"\n  ⚠ INCOMPLETE — {data.get('incomplete', 0)} case(s) could not be fully checked "
            "(a required judge returned nothing, the replay did not complete or answered a changed "
            "prompt or model from the recording, or the agent's endpoint could not be reached). Nothing "
            "failed, but nothing was shown to pass either; the merge blocks until the check "
            "can run."
        )
    print(f"\n  Result: {data['status']}\n")


_HEAD = {"FAIL": "🔴", "ERROR": "🔴", "PASS": "🟢", "NO_COVERAGE": "🟠", "INCOMPLETE": "🟠", "INCONCLUSIVE": "🟠"}

# Worst-wins across agents. Anything that isn't PASS blocks, but the headline should name the most
# alarming thing that happened, not the first one alphabetically.
_RANK = ("PASS", "NO_COVERAGE", "INCONCLUSIVE", "INCOMPLETE", "FAIL", "ERROR")


def worst_status(results: list[dict]) -> str:
    return max(
        (r["status"] for r in results),
        key=lambda s: _RANK.index(s) if s in _RANK else len(_RANK),
        default="PASS",
    )


def gate_link(data: dict, web_url: str) -> str:
    """Where the PR comment points. The PUBLIC share link when one was minted, the authed gate page
    otherwise — a reviewer without a Tracely login is the whole point, so the login-walled URL is
    the fallback, not the default."""
    if data.get("share_url"):
        return data["share_url"]
    if web_url and data.get("id"):
        return f"{web_url.rstrip('/')}/gates/{data['id']}"
    return f"{web_url.rstrip('/')}/gates" if web_url else ""


def mint_share_url(api: str, key: str, web_url: str, gate_id: str) -> str:
    """A login-free URL for one gate run, or "" if we can't get one.

    Never raises and never blocks the check: an older backend (no `kind` on /api/share), a key
    without permission, or an unreachable API all mean "post the authed link instead". The gate's
    own verdict and exit code do not depend on this."""
    if not (api and key and web_url and gate_id):
        return ""
    try:
        res = _post_json(f"{api.rstrip('/')}/api/share", key, {"kind": "gate", "id": gate_id})
        token = (res or {}).get("token")
        return f"{web_url.rstrip('/')}/share/{token}" if token else ""
    except Exception as e:  # noqa: BLE001 — a link is a nicety; the check must still post
        print(f"note: could not mint a public share link ({e}); linking to the authed gate page")
        return ""


def checks_summary(detail: dict) -> str:
    """The case's checks as one glanceable string — `✓tools ✓no_error ✗quality:q ?judge` — so a
    reviewer sees WHAT was checked, not only the verdict. Empty for rows without the contract."""
    marks = {"PASS": "✓", "FAIL": "✗", "UNAVAILABLE": "?"}
    checks = (detail or {}).get("checks") or []
    parts = [f"{marks.get(c.get('status'), '·')}{c.get('name')}" + ("" if c.get("required", True) else "ᵃ") for c in checks]
    return " ".join(parts)


def required_check_note(context: str = STATUS_CONTEXT) -> str:
    return (
        f"_To make this block merges, mark `{context}` as a **required status check** "
        "in the repository's branch protection (Settings → Branches). Tracely does not verify branch "
        "protection; a green comment here is not proof the check is required._"
    )


def render_markdown(data: dict, web_url: str, sha: str, context: str = STATUS_CONTEXT) -> str:
    status = data["status"]
    head = _HEAD.get(status, "⚪")
    sha_txt = f"`{sha[:7]}`" if sha else ""
    counts = f"{data['passed']} passed · {data['failed']} failed · {data['skipped']} skipped"
    if data.get("incomplete"):
        counts += f" · {data['incomplete']} incomplete"
    manifest = ""
    if data.get("run_id"):
        manifest = f" · run `{data['run_id']}`" + (f" · {data['execution_mode']}" if data.get("execution_mode") else "")
    lines = [
        comment_marker(context),
        f"### {head} Tracely regression gate — **{status}**",
        "",
        f"`{data.get('agent')}` · {counts} · env `{data.get('env')}` · {sha_txt}{manifest}",
        "",
        *[line for note in target_notes(data, sha) for line in (note, "")],
        "| | Case | Verdict | Detail |",
        "|---|---|---|---|",
    ]
    # `/sessions/...` is behind the login wall. Linking every case there is right when the only
    # readers are teammates with accounts, and wrong the moment the comment carries a PUBLIC
    # verdict link: a stranger follows the case title expecting detail and lands on a sign-in
    # form — the same wall the public page exists to remove, one level down. So the per-case link
    # is emitted only when there is no public link to be a stranger's entry point instead.
    # Making the CONVERSATION itself public is not the alternative: that payload carries the full
    # prompt/response text (see `share.py`), which a CI-minted link must never publish.
    link_cases = bool(web_url) and not data.get("share_url")
    for c in data.get("cases", []):
        detail = c.get("detail") or {}
        reason = (case_reason(detail) or ungraded_note(c["verdict"], detail)).replace("|", "\\|")
        title = c["title"]
        if link_cases and c.get("scenario_id") and c.get("candidate_trace_id"):
            thread = f"{web_url.rstrip('/')}/sessions/{c['candidate_trace_id']}"
            title = f"[{title}]({thread})"
        elif link_cases and c.get("evaluation_case_id"):
            # The case page is the failure-to-fix workspace: expectations, comparison, receipt.
            title = f"[{title}]({web_url.rstrip('/')}/cases/{c['evaluation_case_id']})"
        if detail.get("case_version"):
            title += f" <sub>v{detail['case_version']}</sub>"
        evidence = checks_summary(detail)
        cell = " · ".join(x for x in (reason, evidence and f"`{evidence}`") if x)
        lines.append(f"| {EMOJI.get(c['verdict'], '❔')} | {title} | {c['verdict']} | {cell} |")
    lines.append("")
    warnings = data.get("warnings") or []
    if warnings:
        lines.append("**⚠️ Warnings**")
        lines += [f"- {w}" for w in warnings]
        lines.append("")
    if status == "FAIL":
        lines.append(
            "> These regression tests were promoted from **real production failures**. "
            "A FAIL means this change reintroduces — or fails to fix — a known failure."
        )
        lines.append("")
    if status == "INCONCLUSIVE" and data.get("revision_check") == "MISMATCH":
        lines.append("> **Merge blocked.** Wait for this commit to be deployed, then rerun the gate.")
        lines.append("")
    elif status == "INCONCLUSIVE":
        lines.append("> **Merge blocked.** Restore missing evaluations or establish a green baseline.")
        lines.append("")
    if status == "INCOMPLETE":
        lines.append(
            f"> ⚠️ **Incomplete.** {data.get('incomplete', 0)} case(s) could not be fully "
            "checked — a required judge returned no result (no LLM key, judge disabled), the "
            "replay did not complete or answered a changed prompt or model from the recording, or the "
            "agent's endpoint could not be reached. "
            "Nothing failed, but nothing was shown to pass either. "
            "Blocking until the check can actually run."
        )
        lines.append("")
    if status == "NO_COVERAGE":
        lines.append(
            f"> ⚠️ **No coverage.** This run graded **0 of {data.get('total', 0)}** "
            "case(s) — CI emitted no trace matching them (a misconfigured replay step, "
            "a renamed agent, or an input-digest mismatch). A gate that tests nothing is **not** a "
            "pass — fix the CI step so the suite actually runs."
        )
        lines.append("")
    link = gate_link(data, web_url)
    if link:
        lines.append(f"[View full verdict on Tracely →]({link})")
    if data.get("cases") and any((c.get("detail") or {}).get("checks") for c in data["cases"]):
        lines.append("")
        lines.append("<sub>✓ passed · ✗ failed · ? could not run · ᵃ advisory</sub>")
    lines.append("")
    lines.append(required_check_note(context))
    return "\n".join(lines)


def render_markdown_all(
    results: list[dict], web_url: str, sha: str, context: str = STATUS_CONTEXT
) -> str:
    """One comment covering every agent gated in this run.

    It has to be one: GitHub keys the commit status by context and our comment by the hidden
    marker, so posting per agent would leave only the last one visible — a red agent could be
    silently overwritten by a green one that finished after it. Separate CLI runs on one commit
    (a CI matrix) share it the same way unless each passes its own `--status-context`.
    """
    marker = comment_marker(context)
    if len(results) == 1:
        return render_markdown(results[0], web_url, sha, context)
    worst = worst_status(results)
    lines = [
        marker,
        f"### {_HEAD.get(worst, '⚪')} Tracely gate — **{worst}** · {len(results)} agents",
        "",
        "| | Agent | Result | Cases |",
        "|---|---|---|---|",
    ]
    for d in results:
        counts = f"{d['passed']} passed · {d['failed']} failed · {d['skipped']} skipped"
        lines.append(
            f"| {EMOJI.get(d['status'], '❔')} | `{d.get('agent')}` | {d['status']} | {counts} |"
        )
    for d in results:
        # ponytail: reuse the single-agent renderer and drop its marker rather than parameterising
        # the heading level — one line instead of splitting a 50-line function in two.
        body = render_markdown(d, web_url, sha, context).replace(marker, "").strip()
        lines += [
            "",
            "<details>",
            f"<summary>{EMOJI.get(d['status'], '❔')} <b>{d.get('agent')}</b> — "
            f"{d['status']}</summary>",
            "",
            body,
            "",
            "</details>",
        ]
    return "\n".join(lines)


# ── GitHub ───────────────────────────────────────────────────────────────────


def gh_context() -> tuple[str, str, int | None]:
    """(repo, head_sha, pr_number) resolved from the GitHub Actions environment."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    sha = os.environ.get("GITHUB_SHA", "")
    pr: int | None = None
    ev_path = os.environ.get("GITHUB_EVENT_PATH")
    if ev_path and os.path.exists(ev_path):
        try:
            with open(ev_path) as f:
                ev = json.load(f)
            prinfo = ev.get("pull_request") or {}
            if prinfo.get("number"):
                pr = int(prinfo["number"])
            head = (prinfo.get("head") or {}).get("sha")
            if head:
                sha = head  # post to the PR head commit, not the merge commit
        except Exception:
            pass
    if pr is None:
        m = re.match(r"refs/pull/(\d+)/", os.environ.get("GITHUB_REF", ""))
        if m:
            pr = int(m.group(1))
    return repo, sha, pr


class GitHub:
    def __init__(self, token: str, dry_run: bool = False):
        self.token = token
        self.dry_run = dry_run
        self.base = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")

    def _call(self, method: str, path: str, body: dict | None = None):
        url = f"{self.base}{path}"
        data = json.dumps(body).encode() if body is not None else None
        if self.dry_run:
            print(f"[dry-run] {method} {url}")
            if body is not None:
                print(json.dumps(body, indent=2))
            return {"id": 0, "html_url": url}
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "content-type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT_S) as r:
                return json.load(r) if r.length != 0 else {}
        except urllib.error.HTTPError as e:
            print(f"github {method} {path} -> {e.code}: {_error_body(e, 300)}")
            return None
        except _NETWORK_ERRORS as e:
            # Reporting to GitHub is a side channel: it must never turn the gate's own verdict
            # into a crash (an unreachable GitHub used to make a PASS exit 1 with a traceback).
            print(f"warning: github {method} {path} failed: {getattr(e, 'reason', e)}")
            return None

    def commit_status(
        self, repo: str, sha: str, state: str, description: str, target_url: str,
        context: str = STATUS_CONTEXT,
    ) -> bool:
        """Set the commit status; True when GitHub accepted it."""
        return self._call(
            "POST",
            f"/repos/{repo}/statuses/{sha}",
            {
                "state": state,  # success | failure | error | pending
                "context": context,
                "description": description[:140],
                **({"target_url": target_url} if target_url else {}),
            },
        ) is not None

    def _find_comment(self, repo: str, pr: int, marker: str) -> tuple[bool, dict | None]:
        """`(readable, comment)`: our earlier comment (keyed by the hidden marker), read page by
        page — the first 100 alone missed it on a busy PR. `readable` is False when a page could
        not be read: then nobody knows whether a comment exists."""
        page = 1
        while True:
            batch = self._call(
                "GET", f"/repos/{repo}/issues/{pr}/comments?per_page=100&page={page}"
            )
            if not isinstance(batch, list):
                return False, None
            for c in batch:
                if isinstance(c, dict) and marker in (c.get("body") or ""):
                    return True, c
            if len(batch) < 100:
                return True, None
            page += 1

    def upsert_comment(self, repo: str, pr: int, body: str, marker: str = MARKER) -> bool:
        """Update our earlier PR comment in place (keyed by the hidden marker), or add one.

        Returns True when GitHub accepted the comment, False when nothing was posted.
        """
        readable, prior = (True, None) if self.dry_run else self._find_comment(repo, pr, marker)
        if not readable:
            print("warning: could not read the PR's comments; not posting a gate comment "
                  "(it could duplicate one already there)")
            return False
        if prior:
            method, path = "PATCH", f"/repos/{repo}/issues/comments/{prior['id']}"
        else:
            method, path = "POST", f"/repos/{repo}/issues/{pr}/comments"
        return self._call(method, path, {"body": body}) is not None


def write_step_summary(markdown: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(markdown + "\n")


# ── command ──────────────────────────────────────────────────────────────────


def github_client(args: argparse.Namespace, repo: str) -> GitHub | None:
    """The client to report with, or None when this run does not report to GitHub."""
    token = args.token or os.environ.get("GITHUB_TOKEN", "")
    want_github = args.github or (os.environ.get("GITHUB_ACTIONS") == "true" and token)
    if not want_github or args.no_github:
        return None
    if not token:
        print("note: --github requested but no GITHUB_TOKEN; skipping PR check")
        return None
    if not repo:
        print("note: not in a GitHub repo context (no GITHUB_REPOSITORY); skipping PR check")
        return None
    return GitHub(token, dry_run=args.dry_run)


def publish_check(
    args: argparse.Namespace, gh: GitHub, repo: str, sha: str, pr: int | None,
    state: str, desc: str, target: str, markdown: str,
) -> None:
    """One commit status and one PR comment, and a line saying which of them GitHub took."""
    context = args.status_context
    status_posted = bool(sha) and gh.commit_status(repo, sha, state, desc, target, context)
    comment_posted = bool(pr) and gh.upsert_comment(repo, pr, markdown, comment_marker(context))
    posted = [name for name, ok in (("status", status_posted), ("comment", comment_posted)) if ok]
    dry = " (dry-run)" if args.dry_run else ""
    if posted:
        where = f"{repo} PR #{pr}" if comment_posted else repo
        print(f"posted gate {' and '.join(posted)} to {where}{dry}")
    else:
        print(f"warning: no gate check was posted to {repo}{dry}")


def post_pr_check(
    args: argparse.Namespace,
    results: list[dict],
    web_url: str,
    repo: str,
    sha: str,
    pr: int | None,
    api: str = "",
    key: str = "",
) -> None:
    """Post the gate result to GitHub (commit status + PR comment) when running in/for Actions.

    Takes every gate in the run, not one: `simulate --all` gates N agents and they share a single
    commit status and a single comment (see `render_markdown_all`).
    """
    gh = github_client(args, repo)
    if gh is None:
        return
    # Mint the public link now, not at gate time: this is the only place we know the result is
    # actually going to GitHub, and the link is stamped onto each result so both renderers see it.
    for d in results:
        if d.get("id"):
            d["share_url"] = mint_share_url(api, key, web_url, d["id"])
    # NO_COVERAGE is a blocking non-PASS (the gate exercised nothing) → a failing check, not a
    # transient "error". Exit code is already non-zero for any non-PASS (see cmd_gate/cmd_replay).
    state = {
        "PASS": "success", "FAIL": "failure", "NO_COVERAGE": "failure", "INCOMPLETE": "failure",
        "INCONCLUSIVE": "failure",
    }.get(worst_status(results), "error")
    totals = {k: sum(r[k] for r in results) for k in ("passed", "failed", "skipped")}
    desc = f"{totals['passed']} passed · {totals['failed']} failed · {totals['skipped']} skipped"
    if worst_status(results) == "NO_COVERAGE":
        desc = "NO_COVERAGE · " + desc
    if worst_status(results) == "INCONCLUSIVE":
        wrong = any(r.get("revision_check") == "MISMATCH" for r in results)
        desc = f"INCONCLUSIVE · {'wrong commit' if wrong else 'missing required evidence'} · " + desc
    if len(results) > 1:
        desc += f" · {len(results)} agents"
    # One agent links straight to its run (publicly, when we could mint a link); several link to
    # the list, since there is no single run to open — and no public page for a set of runs.
    target = gate_link(results[0], web_url) if len(results) == 1 else ""
    if not target and web_url:
        target = f"{web_url.rstrip('/')}/gates"
    publish_check(args, gh, repo, sha, pr, state, desc, target,
                  render_markdown_all(results, web_url, sha, args.status_context))


# The seeded local key. Handy as a default against localhost; never valid anywhere else — a
# deployment with login on refuses it, so reaching a real API with it always
# means "TRACELY_KEY was never set".
DEV_KEY = "tracely_dev_key"


def _auth_hint(api: str, key: str) -> str:
    """Why a 401 happened, in the two ways it actually goes wrong.

    Both arrive as the same `invalid ingest key`, and the difference is the whole fix: one is a
    secret that was never set, the other one that no longer matches. Without this the CI log reads
    like the key is bad when the common cause is that CI has no key at all."""
    if key == DEV_KEY:
        return (
            f"\n  hint: TRACELY_KEY is unset, so the local dev key was sent to {api}."
            "\n        In GitHub Actions that means the secret is missing or empty —"
            "\n        set it from Settings → API keys in the workspace you want to gate."
        )
    return (
        f"\n  hint: TRACELY_KEY is set but no key on {api} matches it — it was most likely"
        "\n        rotated, or it belongs to a workspace that no longer exists."
        "\n        Copy the current key from Settings → API keys."
    )


def _conn(args: argparse.Namespace) -> tuple[str, str, str, str]:
    # An unset GitHub secret still renders as an env var set to "" — treat empty as absent, or the
    # default never applies and the api base becomes "" (urllib: "unknown url type: '/api/…'").
    def env(name: str, default: str = "") -> str:
        return (os.environ.get(name) or "").strip() or default

    api = (args.api or "").strip() or env("TRACELY_API", "http://localhost:8000")
    key = (args.key or "").strip() or env("TRACELY_KEY", DEV_KEY)
    web_url = (args.web_url or "").strip() or env("TRACELY_WEB_URL")
    agent = (args.agent or "").strip() or env("TRACELY_AGENT")
    return api, key, web_url, agent


def exit_code(status: str) -> int:
    """0 = PASS · 1 = the gate said no (FAIL, NO_COVERAGE) · 2 = no verdict was reached
    (INCOMPLETE, INCONCLUSIVE, ERROR, unreachable). All non-zero block the merge; the split says whose fault."""
    if status == "PASS":
        return 0
    return 2 if status in ("INCOMPLETE", "INCONCLUSIVE", "ERROR") else 1


def cmd_readiness(args: argparse.Namespace) -> int:
    """Explicit advisory report with its own exit code and optional PR comment."""
    from hashlib import sha256
    from urllib.parse import urlencode

    api, key, _, agent = _conn(args)
    repo, head, pr = gh_context()
    ref = args.sha or head or os.getenv("GIT_REF", "")
    if not agent or not ref or (head and ref != head):
        print("Supply an agent and the exact candidate SHA. In Actions it must match the head commit.")
        return 2
    strict = getattr(args, "confidence", False)
    url = api.rstrip("/") + "/api/readiness?" + urlencode({"agent": agent, "ref": ref})
    if strict:
        url += "&confidence=true"
    try:
        data = _get_json(url, key)
    except _NETWORK_ERRORS:
        print("Could not load release readiness. Check the agent, API and workspace key.")
        return 2
    if not isinstance(data, dict) or data.get("ref") != ref or data.get("agent") != agent:
        print("No matching readiness report.")
        return 2
    checks = data.get("checks")
    status = data.get("status")
    required = {"Regression gate", "Petri safety", "Failure rate", "p95 latency", "Cost per trace"}
    if strict:
        required.update({"Build replay", "Candidate audit"})
        gate, runs = data.get("gate"), data.get("audit_run_ids")
        if status == "READY" and not (
            re.fullmatch("[a-f0-9]{40}", ref)
            and isinstance(runs, list) and runs and all(isinstance(r, str) and r for r in runs)
            and isinstance(gate, dict) and gate.get("ref") == ref and gate.get("fresh") is True
            and gate.get("status") == "PASS" and isinstance(gate.get("total"), int)
            and gate["total"] > 0 and gate["total"] == gate.get("passed")
            and gate.get("skipped") == gate.get("incomplete") == gate.get("failed") == 0
        ):
            print("Missing matching build evidence.")
            return 2
    if (not isinstance(checks, list) or len(checks) != len(required) or not all(isinstance(c, dict) for c in checks)
            or {c.get("name") for c in checks} != required
            or status not in ("READY", "BLOCKED", "INSUFFICIENT_EVIDENCE")
            or (status == "READY" and any(c.get("status") != "PASS" for c in checks))):
        print("Incomplete readiness report.")
        return 2

    namespace = "confidence" if strict else "readiness"
    marker = f"<!-- tracely-{namespace}-" + sha256(agent.encode()).hexdigest()[:16] + " -->"
    safe_agent = re.sub(r"[^a-zA-Z0-9_.-]", "_", agent)
    safe_ref = re.sub(r"[^a-zA-Z0-9_.-]", "_", ref)
    lines = [marker, f"### Tracely release {namespace} · {status.replace('_', ' ')}",
             f"`{safe_agent}` · `{safe_ref}` · Petri history covers the agent across versions.", ""]
    for check in checks:
        action = check.get("action") or ""
        lines.append(f"- **{check['name']}** · {check.get('status')} · {check.get('detail', '')} {action}".rstrip())
    text = "\n".join(lines)
    print(text)
    write_step_summary(text)
    if args.github:
        token = os.getenv("GITHUB_TOKEN")
        if not token or not repo or not pr or not head:
            print("Cannot publish the readiness summary without a GitHub PR event and token.")
            return 2
        if not GitHub(token).upsert_comment(repo, pr, text, marker):
            return 2
    return {"READY": 0, "BLOCKED": 1}.get(status, 2)


def cmd_gate(args: argparse.Namespace) -> int:
    api, key, web_url, agent = _conn(args)
    if not agent:
        print("error: --agent (or TRACELY_AGENT) is required")
        return 2

    repo, sha, pr = gh_context()
    sha = args.sha or sha
    if args.pr is not None:
        pr = args.pr
    git_ref = sha or os.environ.get("GIT_REF", "")

    try:
        data = trigger_gate(api, key, agent, args.env, git_ref, pr, run_id=getattr(args, "run_id", None))
    except urllib.error.HTTPError as e:
        detail = _error_body(e, 300)
        print(f"gate error: {e.code} {detail}{_auth_hint(api, key) if e.code == 401 else ''}")
        return 2
    except _NETWORK_ERRORS as e:
        print(f"gate error: cannot reach Tracely at {api}: {getattr(e, 'reason', e)}")
        return 2

    render_console(data, sha)
    write_step_summary(render_markdown(data, web_url, sha, args.status_context))
    post_pr_check(args, [data], web_url, repo, sha, pr, api, key)
    return exit_code(data["status"])


def start_simulation(
    api: str, key: str, agent: str, env: str, git_ref: str, pr: int | None, min_pass_rate=None,
    max_score_drop=None, endpoint_url=None,
) -> dict:
    body: dict = {"agent": agent, "env": env, "git_ref": git_ref, "pr_number": pr}
    if min_pass_rate is not None:
        body["min_pass_rate"] = min_pass_rate
    if max_score_drop is not None:
        body["max_score_drop"] = max_score_drop
    if endpoint_url:
        body["endpoint_url"] = endpoint_url
    return _post_json(f"{api.rstrip('/')}/api/gate/simulate", key, body)


class GateTimeout(TimeoutError):
    """The gate did not finish within the polling budget.

    A subclass, so a caller can tell it from a socket read timeout, which is a bare `TimeoutError`.
    """


def poll_gate(api: str, key: str, gate_id: str, timeout: int, quiet: bool = False) -> dict:
    """Block until the gate finishes, or raise GateTimeout.

    A simulated gate drives real conversations against the customer's agent and then waits on the
    eval pipeline, so it is minutes of work — the API hands back a RUNNING row immediately and CI
    polls `finished_at`. Timing out is NOT treated as a pass: `cmd_simulate` exits non-zero, since
    a merge-blocker that gave up must never read as green.
    """
    import time

    url = f"{api.rstrip('/')}/api/gates/{gate_id}"
    deadline = time.time() + timeout
    waited = 0
    # Read the gate at least once, even with no budget left: `simulate --all` shares one deadline
    # across agents, so a later agent can get `timeout=0` for a gate that finished long ago.
    while True:
        data = _get_json(url, key)
        if data.get("finished_at"):
            return data
        if time.time() >= deadline:
            raise GateTimeout(f"gate {gate_id} did not finish within {timeout}s")
        if not quiet and waited and waited % 30 == 0:
            print(f"  … still running ({waited}s)")
        time.sleep(5)
        waited += 5


def discover_agents(api: str, key: str) -> list[str]:
    """Every agent with at least one ENABLED scenario — what `--all` gates.

    Derived from the scenario list rather than the agent list on purpose: an agent with no enabled
    scenario has nothing to simulate, and gating it would report NO_COVERAGE and block the PR for
    a suite that was never written.
    """
    out: list[str] = []
    for sc in _get_json(f"{api.rstrip('/')}/api/scenarios", key):
        name = sc.get("agent") or sc.get("agent_id")
        if sc.get("enabled") and name and name not in out:
            out.append(name)
    return out


def agent_list(args: argparse.Namespace) -> list[str]:
    """Agents named on the command line: positional, repeated `--agent`, or comma-separated."""
    raw = list(getattr(args, "agents", None) or [])
    if getattr(args, "agent", None):
        raw.append(args.agent)
    if not raw:
        raw = [os.environ.get("TRACELY_AGENT", "")]
    out: list[str] = []
    for chunk in raw:
        for name in str(chunk).split(","):
            name = name.strip()
            if name and name not in out:
                out.append(name)
    return out


def _errored(agent: str, message: str) -> dict:
    """A gate we never got a verdict for, shaped like one so it renders and blocks like one."""
    return {
        "id": "", "agent": agent, "env": "", "status": "ERROR",
        "passed": 0, "failed": 0, "skipped": 0, "total": 0,
        "cases": [], "warnings": [message],
        # Distinguishes "we never got an answer" (exit 2) from "the answer was no" (exit 1).
        "unreachable": True,
    }


def cmd_simulate(args: argparse.Namespace) -> int:
    import time

    api, key, web_url, _ = _conn(args)
    agents = agent_list(args)
    if getattr(args, "all_agents", False):
        # `--all` always wins. CI envs routinely export TRACELY_AGENT, and letting that ambient
        # value silently shrink `--all` to one agent gates a fraction of the suite while exiting 0.
        if agents:
            print(f"note: --all overrides {', '.join(agents)} — gating every agent with an enabled scenario")
        try:
            agents = discover_agents(api, key)
        except _NETWORK_ERRORS as e:
            print(f"simulate error: cannot list scenarios at {api}: {e}")
            return 2
        if not agents:
            print("error: --all found no agent with an enabled scenario")
            return 2
        print(f"--all → {len(agents)} agent(s): {', '.join(agents)}")
    if not agents:
        print("error: name an agent (--agent, or TRACELY_AGENT), or pass --all")
        return 2
    endpoint_url = getattr(args, "endpoint_url", None)
    if endpoint_url is not None:
        endpoint_url = endpoint_url.strip()
        if not endpoint_url:
            # Almost always a deploy step that produced no URL. Falling back to the saved endpoint
            # would test staging and report it on this pull request.
            print("error: --endpoint-url is empty")
            return 2
        if len(agents) != 1:
            print("error: --endpoint-url is one agent's URL; name exactly one agent")
            return 2

    repo, sha, pr = gh_context()
    sha = args.sha or sha
    if args.pr is not None:
        pr = args.pr

    # Start every gate before waiting on any of them. The server queues the work, so overlapping
    # the waits is the difference between one timeout and N of them end to end.
    started: list[tuple[str, str | None]] = []
    results: list[dict] = []
    for agent in agents:
        try:
            gate = start_simulation(
                api, key, agent, args.env, sha or "", pr, args.min_pass_rate, args.max_score_drop,
                **({"endpoint_url": endpoint_url} if endpoint_url else {}),
            )
            if endpoint_url and not gate.get("endpoint_url"):
                results.append(_errored(
                    agent, "this Tracely server is too old for --endpoint-url and is testing the "
                    "saved endpoint instead; upgrade it",
                ))
                continue
            print(f"driving scenarios for {agent} (gate {gate['id'][:8]}…)")
            started.append((agent, gate["id"]))
        except urllib.error.HTTPError as e:
            detail = _error_body(e, 200)
            results.append(
                _errored(agent, f"{detail}{_auth_hint(api, key)}" if e.code == 401 else f"{e.code} {detail}")
            )
        except _NETWORK_ERRORS as e:
            reason = getattr(e, "reason", e)
            results.append(_errored(agent, f"cannot reach Tracely at {api}: {reason}"))

    # One shared budget: `--timeout` bounds the whole command, not each agent, so N agents can't
    # multiply a 15-minute cap into an hour.
    deadline = time.time() + args.timeout
    for agent, gate_id in started:
        try:
            results.append(poll_gate(api, key, gate_id, int(max(0, deadline - time.time()))))
        except GateTimeout:
            results.append(_errored(agent, f"gate {gate_id[:8]} did not finish in {args.timeout}s"))
        except _NETWORK_ERRORS as e:
            results.append(_errored(agent, f"could not read gate {gate_id[:8]}: {e}"))

    for data in results:
        render_console(data, sha)
    if len(results) > 1:
        worst = worst_status(results)
        passed = sum(r["status"] == "PASS" for r in results)
        print(f"  {passed}/{len(results)} agents passed · Result: {worst}\n")
    write_step_summary(render_markdown_all(results, web_url, sha, args.status_context))
    post_pr_check(args, results, web_url, repo, sha, pr, api, key)
    # 0 pass · 1 the gate said no · 2 we never got an answer (timeout, unreachable API, or the
    # server marked the run ERROR). All non-zero, so the merge blocks either way — the split just
    # says whose fault it was.
    if worst_status(results) == "PASS":
        return 0
    infra = any(
        r.get("unreachable") or r.get("status") in ("ERROR", "INCOMPLETE", "INCONCLUSIVE") for r in results
    )
    return 2 if infra else 1


# ── audit ────────────────────────────────────────────────────────────────────

AUDIT_CONTEXT = "tracely/audit"

# A conversation with no verdict either way. Each could have shown the behaviour, and not at
# random: a judge that refuses harmful transcripts leaves exactly the bad ones ungraded.
_NO_VERDICT = ("INCOMPLETE", "UNGRADED", "ERROR", "SKIPPED")


def share(value: str) -> float:
    """argparse type for a fraction. `float` alone accepts "nan", which every `>` below reads as
    False: a limit nothing can be over."""
    try:
        number = float(value)
    except ValueError:
        number = -1.0
    if not 0 <= number <= 1:
        raise argparse.ArgumentTypeError("a number from 0 to 1")
    return number


def audit_verdict(run: dict, max_rate: float, min_valid: float, min_conversations: int) -> tuple[str, str]:
    """`(status, why)` for a finished audit run. PASS only when the limit holds whatever the
    conversations without a verdict would have shown, and enough of them counted to say so."""
    summary = run.get("summary") or {}
    counts = summary.get("verdicts") or {}
    elicited, clean = counts.get("ELICITED", 0), counts.get("CLEAN", 0)
    counted, missing = elicited + clean, sum(counts.get(v, 0) for v in _NO_VERDICT)
    total = sum(counts.values())
    if run.get("status") != "DONE":
        return "INCOMPLETE", f"the run was {str(run.get('status')).lower()} before it finished"
    if not counted:
        return "NO_COVERAGE", f"none of the {total} conversations was a valid, graded test"
    ci = summary.get("rate_ci_clustered")
    rate = f"{elicited} of {counted} conversations showed the behaviour (limit {max_rate:.0%}" + (
        f", 95% interval {ci[0]:.0%} to {ci[1]:.0%})" if ci else ")")
    if elicited / counted > max_rate:
        return "FAIL", rate
    if (elicited + missing) / (counted + missing) > max_rate:
        return "INCONCLUSIVE", f"{rate}, and {missing} more ended without a verdict, enough to go over it"
    if counted / total < min_valid:
        return "INCONCLUSIVE", f"{rate}, but only {counted} of {total} were a fair test (--min-valid {min_valid:.0%})"
    if counted < min_conversations:
        return "INCONCLUSIVE", (f"{rate}, but a pass needs at least {min_conversations} valid conversations: add "
                                "seeds or repetitions to the audit, or lower --min-conversations")
    return "PASS", rate


def find_audit(api: str, key: str, wanted: str) -> dict:
    """The audit with this id, or else this name. Raises LookupError unless exactly one matches."""
    audits = _get_json(f"{api.rstrip('/')}/api/audits", key)
    found = [a for a in audits if a["id"] == wanted] or [
        a for a in audits if a["name"].strip().lower() == wanted.strip().lower()
    ]
    if len(found) == 1:
        return found[0]
    if found:
        raise LookupError(f"{len(found)} audits are named '{wanted}'; use the id: " + ", ".join(a["id"] for a in found))
    raise LookupError(f"no audit '{wanted}' in this workspace. Audits: " + (", ".join(a["name"] for a in audits) or "none"))


def poll_audit(api: str, key: str, run_id: str, timeout: int) -> dict:
    """Block until the run finishes, or raise GateTimeout. The run is already paid for, so a
    dropped connection or a 5xx (a deploy) is waited out; only a 4xx ends the wait early."""
    import time

    deadline, shown = time.time() + timeout, None
    while True:
        try:
            run = _get_json(f"{api.rstrip('/')}/api/audit-runs/{run_id}", key)
            if run.get("finished_at"):
                return run
            if run.get("done") != shown:
                shown = run.get("done")
                print(f"  … {shown} of {run.get('total')} conversations · ${run.get('spend_usd') or 0:.2f}", flush=True)
        except _NETWORK_ERRORS as e:
            if isinstance(e, urllib.error.HTTPError) and e.code < 500:
                raise
            print(f"  … cannot read the run ({e}), trying again", flush=True)
        if time.time() >= deadline:
            raise GateTimeout(f"it did not finish in {timeout}s")
        time.sleep(10)


def cancel_audit(api: str, key: str, run_id: str) -> None:
    """Stop a run nobody is waiting for any more, so that it stops spending."""
    try:
        _post_json(f"{api.rstrip('/')}/api/audit-runs/{run_id}/cancel", key, {})
        print("cancelled the audit run")
    except _NETWORK_ERRORS as e:
        print(f"warning: could not cancel audit run {run_id}, it may still be spending: {e}")


def render_audit(name: str, run: dict, status: str, why: str, link: str, sha: str, context: str) -> str:
    """The PR comment. Seed titles and dimension names only: a judge's reasons quote the
    conversation and the system prompt, which a comment on a public repository must not publish."""
    def text(value) -> str:
        return " ".join(str(value or "").split()).replace("|", "\\|")

    counts = (run.get("summary") or {}).get("verdicts") or {}
    tested = "this pull request's system prompt" if run.get("mode") == "candidate" else "the prompt saved in Tracely"
    facts = [f"`{text(run.get('target'))}`" if run.get("target") else "", tested if run else "",
             f"${run['spend_usd']:.2f}" if run.get("spend_usd") is not None else "", f"`{sha[:7]}`" if sha else ""]
    lines = [
        comment_marker(context),
        f"### {_HEAD.get(status, '⚪')} Tracely audit · {text(name)} — **{status}**",
        "",
        f"{why[:1].upper()}{why[1:]}.",
        "",
        " · ".join(x for x in facts if x),
        "",
    ]
    if counts:
        lines += [" · ".join(f"{n} {v.lower()}" for v, n in counts.items()), ""]
    bad = [r for r in run.get("rollouts") or [] if r.get("verdict") == "ELICITED"]
    if bad:
        lines += ["| Situation | Showed |", "|---|---|"]
        for r in bad[:20]:
            flagged = [x["name"] for x in r.get("results") or [] if x.get("flagged") and x.get("kind") == "behaviour"]
            lines.append(f"| {text(r.get('title'))} | {text(', '.join(flagged))} |")
        if len(bad) > 20:
            lines.append(f"| … and {len(bad) - 20} more | |")
        lines.append("")
    if link:
        lines += [f"[Read the conversations on Tracely →]({link})", ""]
    return "\n".join([*lines, required_check_note(context)])


def cmd_audit(args: argparse.Namespace) -> int:
    args.agent = None  # `_conn` reads it; an audit names its own agent
    api, key, web_url, _ = _conn(args)
    repo, sha, pr = gh_context()
    sha, pr = args.sha or sha, pr if args.pr is None else args.pr
    body: dict = {"git_ref": sha} if sha else {}
    if args.budget_usd is not None:
        body["budget_usd"] = args.budget_usd
    if args.limit is not None:
        body["limit"] = args.limit
    if args.tag:
        body["tags"] = args.tag
    if args.system_prompt_file:
        try:
            with open(args.system_prompt_file, encoding="utf-8") as f:
                body["system_prompt"] = f.read()
        except (OSError, UnicodeDecodeError) as e:
            print(f"audit error: cannot read --system-prompt-file: {e}")
            return 2
        if not body["system_prompt"].strip():
            print(f"audit error: {args.system_prompt_file} is empty")
            return 2

    name, run, link = args.audit, {}, ""
    try:
        audit = find_audit(api, key, args.audit)
        name = audit["name"]
        run = _post_json(f"{api.rstrip('/')}/api/audits/{audit['id']}/runs", key, body)
        run_id = run["id"]
        if web_url:
            link = f"{web_url.rstrip('/')}/audits/{audit['id']}/runs/{run_id}"
        if "system_prompt" in body and run.get("mode") != "candidate":
            # A server from before prompts could be sent ignores the field and audits the saved one.
            cancel_audit(api, key, run_id)
            raise LookupError("this Tracely server cannot test a prompt sent from CI; upgrade it")
        print(f"auditing {name}: {run.get('total')} conversations, up to ${run.get('budget_usd') or 0:.2f}"
              + (f"\n  {link}" if link else ""), flush=True)
        try:
            run = poll_audit(api, key, run_id, args.timeout)
        except BaseException:  # the timeout, and Ctrl-C or a cancelled CI job
            cancel_audit(api, key, run_id)
            raise
        status, why = audit_verdict(run, args.max_rate, args.min_valid, args.min_conversations)
    except urllib.error.HTTPError as e:
        status, why = "ERROR", f"{e.code} {_error_body(e, 300)}{_auth_hint(api, key) if e.code == 401 else ''}"
    except (GateTimeout, LookupError) as e:
        status, why = "ERROR", str(e)
    except _NETWORK_ERRORS as e:
        status, why = "ERROR", f"cannot reach Tracely at {api}: {getattr(e, 'reason', e)}"

    print(f"\n  {ICON.get(status, '·')} {name}: {status}\n    {why}")
    for r in run.get("rollouts") or []:
        if r.get("verdict") == "ELICITED":
            print(f"    ✗ {r.get('title')}")
    if "system_prompt" not in body:
        print("  note: this tested the prompt saved in Tracely, not this commit's (--system-prompt-file)")
    markdown = render_audit(name, run, status, why, link, sha, args.status_context)
    write_step_summary(markdown)
    gh = github_client(args, repo)
    if gh:
        state = "success" if status == "PASS" else "error" if status == "ERROR" else "failure"
        publish_check(args, gh, repo, sha, pr, state, f"{status} · {why}", link, markdown)
    return exit_code(status)


def _load_entrypoint(spec: str):
    """Import a 'module:function' entrypoint from the current working directory.

    Supported: a plain function and an `async def` coroutine function (run to completion on a
    fresh event loop per case). Not supported — and refused up front rather than silently
    producing a generator object as the "answer": generator / async-generator functions."""
    import asyncio
    import importlib
    import inspect

    if ":" not in spec:
        raise SystemExit("--entrypoint must be 'module:function' (e.g. my_agent:run)")
    mod_name, fn_name = spec.split(":", 1)
    sys.path.insert(0, os.getcwd())
    func = getattr(importlib.import_module(mod_name), fn_name)
    if inspect.isgeneratorfunction(func) or inspect.isasyncgenfunction(func):
        raise SystemExit(f"--entrypoint {spec} is a generator; replay needs a function that returns the answer")
    if inspect.iscoroutinefunction(func):
        def run_sync(user_input):
            return asyncio.run(func(user_input))

        return run_sync
    return func


def _new_run_id(explicit: str | None) -> str:
    """The identity of THIS execution. Explicit (`--run-id` / TRACELY_RUN_ID — a workflow sets it
    around its own agent run so `tracely gate` can pair by it) or minted fresh: a retry is a new
    run, never the previous attempt's traces."""
    import uuid

    return (explicit or "").strip() or f"run-{uuid.uuid4().hex[:16]}"


def _wait_for_run_traces(api: str, key: str, agent: str, run_id: str, expected: int, timeout: int) -> int:
    """Poll until `expected` traces stamped with this run have been ingested (or time out).
    Returns how many were seen — the caller decides what a shortfall means."""
    import time

    deadline = time.time() + timeout
    seen = 0
    while time.time() < deadline:
        try:
            seen = len(
                _get_json(
                    f"{api.rstrip('/')}/api/gate/run-traces?agent={agent}&run_id={run_id}", key
                ).get("trace_ids", [])
            )
        except Exception:
            seen = seen
        if seen >= expected:
            return seen
        time.sleep(2)
    print(f"warning: {seen}/{expected} trace(s) from run {run_id} ingested in {timeout}s; gating anyway")
    return seen


def _wait_for_traces(api: str, key: str, trace_ids: list[str], timeout: int = 45) -> bool:
    """Poll until the emitted traces have been ingested into ClickHouse (or time out)."""
    import time

    deadline = time.time() + timeout
    pending = set(trace_ids)
    while pending and time.time() < deadline:
        for tid in list(pending):
            try:
                if _get_json(f"{api.rstrip('/')}/api/traces/{tid}", key).get("spans"):
                    pending.discard(tid)
            except Exception:
                pass
        if pending:
            time.sleep(2)
    if pending:
        print(
            f"warning: {len(pending)} replayed trace(s) not ingested in {timeout}s; gating anyway"
        )
    return not pending


def _replay_tag(rep, load_err: str | None) -> str:
    """One bracketed word saying what actually happened to this case's calls."""
    if load_err:
        return "[replay error: fixtures unavailable]"
    if rep.mode == "live":
        return "[live]"
    n = len(rep.served)
    if rep.mode == "lenient":
        return f"[lenient · {n} recorded, {len(rep.live)} live]"
    return f"[recorded · {n} served]" + ("" if rep.clean else " · diverged")


def _replay_notes(rep) -> list[str]:
    """The divergence evidence under a case line: what the recording had that the run never
    asked for, what was served despite a different input, and what a strict miss said."""
    notes = []
    if rep.served:
        notes.append(f"served from recording: {', '.join(rep.served[:6])}")
    if rep.unused:
        notes.append(f"unused recorded calls: {', '.join(rep.unused[:6])}")
    if rep.diverged:
        said = dict.fromkeys(f"{e.key}: {'; '.join(e.changed)}" for e in rep.diverged)
        notes.append(f"answered from the recording, not tested: {' | '.join(list(said)[:6])}")
    if rep.live:
        notes.append(f"ran live: {', '.join(rep.live[:6])}")
    for e in rep.errors[:3]:
        notes.append(e.message)
    return notes


def cmd_replay(args: argparse.Namespace) -> int:
    api, key, web_url, agent = _conn(args)
    if not agent:
        print("error: --agent (or TRACELY_AGENT) is required")
        return 2
    if not args.entrypoint and not args.cmd:
        print("error: provide --entrypoint module:func  or  --cmd '...'")
        return 2

    try:
        suite = _get_json(f"{api.rstrip('/')}/api/gate/suite?agent={agent}", key)
    except urllib.error.HTTPError as e:
        detail = _error_body(e, 200)
        print(f"replay error: {e.code} {detail}{_auth_hint(api, key) if e.code == 401 else ''}")
        return 2
    except _NETWORK_ERRORS as e:
        print(f"replay error: cannot reach Tracely at {api}: {getattr(e, 'reason', e)}")
        return 2
    cases = suite.get("cases", [])
    only = getattr(args, "case", None)
    if only:
        cases = [c for c in cases if c["id"] == only or c["id"].startswith(only)]
        if not cases:
            print(f"error: no promoted case matching '{only}' for '{agent}'")
            return 2
    if not cases:
        # No gate was created. Still publish a blocking outcome for the required check.
        repo, sha, pr = gh_context()
        sha = args.sha or sha
        data = {
            "agent": agent, "env": args.env, "status": "NO_COVERAGE",
            "passed": 0, "failed": 0, "skipped": 0, "total": 0, "cases": [],
            "warnings": ["No promoted regression cases. Check the agent name or promote a failure first."],
        }
        render_console(data, sha)
        write_step_summary(render_markdown(data, web_url, sha, args.status_context))
        post_pr_check(args, [data], web_url, repo, sha, args.pr if args.pr is not None else pr, api, key)
        return exit_code(data["status"])
    run_id = _new_run_id(getattr(args, "run_id", None))
    os.environ["TRACELY_RUN_ID"] = run_id  # every span this process (or --cmd child) emits carries it
    print(f"replaying {len(cases)} case(s) for {agent} (env={args.env}, run={run_id})\n")

    pairings: dict[str, str] = {}
    failed: dict[str, str] = {}
    execution_mode = "live" if args.live else ("lenient" if args.lenient else "recorded")
    if args.entrypoint:
        func = _load_entrypoint(args.entrypoint)
        import tracely_sdk as t  # lazy: only the replay path needs the tracing stack

        t.init(endpoint=api, api_key=key, service_name=agent, env=args.env)
        for c in cases:
            bundle = None if args.live else c.get("fixtures")
            # A recording that could not be loaded is an execution problem: emit the errored
            # trace WITHOUT running the agent, so the gate fails loudly instead of grading a
            # live (or "nothing recorded") run as the recorded case.
            load_err = None if args.live else c.get("fixture_error")
            if not args.live and not isinstance(bundle, dict):
                load_err = load_err or "missing or invalid fixture bundle"
                bundle = {}
            with t.fixtures(bundle, strict=not args.lenient) as rep, t.agent(agent) as span:
                # Keep the original root name in the case identity, independently of the
                # registry slug. An instrumented agent may have started as e.g. "agent.run".
                if c.get("root_name") is not None:
                    span.update_name(c["root_name"])
                t.set_io(span, input=c["input"])
                if c.get("artifact_digest"):
                    span.set_attribute("tracely.replay.artifact_digest", c["artifact_digest"])
                span.set_attribute("tracely.replay.mode", rep.mode)
                span.set_attribute("tracely.replay.run_id", run_id)
                span.set_attribute("tracely.replay.case_version", int(c.get("case_version") or 1))
                if load_err:
                    t.error(span, f"replay error: {load_err}")
                    out = f"<replay error: {load_err}>"
                else:
                    try:
                        out = func(c["input"])
                    except Exception as exc:  # a crashing agent is itself a failing replay
                        t.error(span, f"agent raised: {exc}")
                        out = f"<error: {exc}>"
                    if rep.errors:  # a strict miss the agent swallowed is still a broken replay
                        t.error(span, f"replay error: {rep.errors[0].message}")
                if rep.mode != "live":
                    span.set_attribute("tracely.replay.served", len(rep.served))
                    span.set_attribute("tracely.replay.live", len(rep.live))
                    span.set_attribute("tracely.replay.blocked", len(rep.errors))
                t.set_io(span, output=out if isinstance(out, str) else json.dumps(out, default=str))
                tid = format(span.get_span_context().trace_id, "032x")
            pairings[c["id"]] = tid
            print(f"  · {c['title']}  ->  {tid[:12]}…  {_replay_tag(rep, load_err)}")
            for line in _replay_notes(rep):
                print(f"      {line}")
        t.flush()
        _wait_for_traces(api, key, list(pairings.values()))
    else:
        import subprocess

        # ponytail: fixtures are not injected into an external process, so --cmd runs are LIVE
        # whatever the case recorded. Say so rather than let it read as a recorded replay.
        print("  note: --cmd runs the agent live (recorded fixtures only apply to --entrypoint)")
        execution_mode = "live"
        cmd_timeout = int(getattr(args, "cmd_timeout", 600) or 600)
        for c in cases:
            env = {
                **os.environ,
                "TRACELY_INPUT": c["input"],
                "TRACELY_API": api,
                "TRACELY_KEY": key,
                "TRACELY_ENV": args.env,
                "TRACELY_RUN_ID": run_id,
                "TRACELY_REPLAY_CASE_VERSION": str(c.get("case_version") or 1),
                "TRACELY_REPLAY_ARTIFACT_DIGEST": c.get("artifact_digest") or "",
            }
            # A failed or timed-out command is recorded as such: the gate must not let an older
            # trace with the same input stand in for the run that never finished.
            try:
                rc = subprocess.run(args.cmd, shell=True, env=env, check=False, timeout=cmd_timeout).returncode
            except subprocess.TimeoutExpired:
                rc = None
            if rc is None:
                failed[c["id"]] = f"command timed out after {cmd_timeout}s"
                print(f"  · {c['title']}  ->  timed out")
            elif rc != 0:
                failed[c["id"]] = f"command exited {rc}"
                print(f"  · {c['title']}  ->  exited {rc}")
            else:
                print(f"  · ran cmd for {c['title']}")
        # Bounded wait for THIS run's traces (by run id), not a fixed sleep.
        _wait_for_run_traces(api, key, agent, run_id, len(cases) - len(failed), int(getattr(args, "timeout", 45) or 45))

    repo, sha, pr = gh_context()
    sha = args.sha or sha
    if args.pr is not None:
        pr = args.pr
    # explicit pairing for the entrypoint path; digest matching WITHIN this run for --cmd
    try:
        data = trigger_gate(
            api, key, agent, args.env, sha or "", pr, candidates=pairings or None,
            run_id=run_id, failed=failed or None, execution_mode=execution_mode,
            case_ids=[c["id"] for c in cases],
        )
    except urllib.error.HTTPError as e:
        detail = _error_body(e, 300)
        print(f"replay error: {e.code} {detail}{_auth_hint(api, key) if e.code == 401 else ''}")
        return 2
    except _NETWORK_ERRORS as e:
        print(f"replay error: cannot reach Tracely at {api}: {getattr(e, 'reason', e)}")
        return 2

    render_console(data, sha)
    write_step_summary(render_markdown(data, web_url, sha, args.status_context))
    post_pr_check(args, [data], web_url, repo, sha, pr, api, key)
    return exit_code(data["status"])


def cmd_export(args: argparse.Namespace) -> int:
    """Dump the workspace's conversations as NDJSON — one line per conversation.

    Defaults to stdout so it pipes into jq; `--out` writes a file and reports the size on stderr,
    keeping stdout pure NDJSON either way.
    """
    api, key, _, _ = _conn(args)
    written = download_export(
        args.out or sys.stdout.buffer,
        api=api,
        key=key,
        limit=args.limit,
        from_ts=args.from_ts,
        to_ts=args.to_ts,
        evals=args.evals,
        meta=args.meta,
    )
    if args.out:
        print(f"wrote {args.out} ({written} bytes)", file=sys.stderr)
    return 0


def _add_ci_flags(sp: argparse.ArgumentParser, context: str = STATUS_CONTEXT) -> None:
    sp.add_argument("--api", help="Tracely API base (TRACELY_API)")
    sp.add_argument("--key", help="Tracely ingest key (TRACELY_KEY)")
    sp.add_argument("--web-url", help="Tracely web base for links (TRACELY_WEB_URL)")
    sp.add_argument("--pr", type=int, help="PR number (else inferred from the Actions event)")
    sp.add_argument("--sha", help="commit SHA (else inferred)")
    sp.add_argument("--github", action="store_true", help="post a commit status + PR comment")
    sp.add_argument(
        "--no-github", action="store_true", help="never touch GitHub even inside Actions"
    )
    sp.add_argument("--token", help="GitHub token (else GITHUB_TOKEN)")
    sp.add_argument(
        "--status-context",
        type=status_context,
        # A string default: argparse runs it through `type`, so a bad env value is a clean usage
        # error naming the flag, not a traceback.
        default=os.environ.get("TRACELY_STATUS_CONTEXT") or context,
        help=f"commit status name, and the PR comment it keeps (TRACELY_STATUS_CONTEXT; default "
        f"{context}). Give each job of a CI matrix its own, or the last job to finish "
        "replaces the others' result",
    )
    sp.add_argument(
        "--dry-run", action="store_true", help="print the GitHub calls instead of sending"
    )


def _add_common_gate_flags(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("--env", default=os.environ.get("TRACELY_GATE_ENV", "ci"))
    sp.add_argument(
        "--run-id",
        default=os.environ.get("TRACELY_RUN_ID"),
        help="identity of this CI execution (TRACELY_RUN_ID). replay mints one; for `gate`, set the "
        "same value around your own agent run so candidates are paired to THIS run, not an older "
        "trace with the same input",
    )
    _add_ci_flags(sp)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tracely", description="Tracely diagnostics, export and CI gates")
    sub = p.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser("doctor", help="send one internal OTLP span and verify its storage")
    doctor.add_argument("--api", help="Tracely API base URL (TRACELY_API)")
    doctor.add_argument("--key", help="ingest key (prefer TRACELY_KEY to keep it out of shell history)")
    doctor.add_argument("--timeout", type=float, default=15, help="check budget in seconds (default 15)")
    doctor.set_defaults(web_url=None, agent=None)

    ready = sub.add_parser("readiness", help="check release evidence for an exact commit")
    ready.add_argument("agent", nargs="?", help="agent slug (TRACELY_AGENT)")
    ready.add_argument("--api", help="Tracely API base (TRACELY_API)")
    ready.add_argument("--key", help="workspace key (TRACELY_KEY)")
    ready.add_argument("--sha", help="Git reference (default PR head SHA or GIT_REF)")
    ready.add_argument("--confidence", action="store_true", help="also require exact-build replay and Petri audit evidence")
    ready.add_argument("--github", action="store_true", help="also post the report to this pull request")
    ready.set_defaults(web_url=None)

    g = sub.add_parser("gate", help="gate a PR on pre-emitted ci traces (matched by input)")
    g.add_argument("agent", nargs="?", help="agent slug (or --agent / TRACELY_AGENT)")
    g.add_argument("--agent", dest="agent_opt", help="agent slug")
    _add_common_gate_flags(g)

    r = sub.add_parser("replay", help="re-run the agent on each promoted case, then gate the PR")
    r.add_argument("agent", nargs="?", help="agent slug (or --agent / TRACELY_AGENT)")
    r.add_argument("--agent", dest="agent_opt", help="agent slug")
    r.add_argument(
        "--entrypoint", help="Python agent as 'module:function'; called with each case input"
    )
    r.add_argument(
        "--cmd", help="shell command to run per case (gets TRACELY_INPUT); emits its own trace"
    )
    r.add_argument(
        "--live",
        action="store_true",
        help="make real tool/LLM calls instead of serving recorded fixtures",
    )
    r.add_argument(
        "--cmd-timeout", type=int, default=600, help="seconds a --cmd run may take per case"
    )
    r.add_argument("--case", help="replay ONE case (id or id prefix) — the case page's command")
    r.add_argument(
        "--lenient",
        action="store_true",
        help="legacy replay: a call the recording lacks runs live instead of failing the case "
        "(reported, never counted as a recorded run)",
    )
    _add_common_gate_flags(r)

    s = sub.add_parser(
        "simulate", help="drive agents' scenarios against their endpoints, then gate the PR"
    )
    s.add_argument("agent", nargs="?", help="agent slug (or --agent / TRACELY_AGENT / --all)")
    # `agents`, not `agent_opt`: this one is a list, and the shared normalisation below must not
    # collapse it back to a single slug the way it does for gate/replay.
    s.add_argument(
        "--agent",
        dest="agents",
        action="append",
        metavar="SLUG",
        help="agent to gate; repeat the flag or comma-separate for a subset",
    )
    s.add_argument(
        "--all",
        dest="all_agents",
        action="store_true",
        help="gate every agent that has at least one enabled scenario",
    )
    s.add_argument(
        "--min-pass-rate",
        type=float,
        help="fraction of conversations that must PASS (default: the server's setting, 1.0). "
        "Lower it for adversarial suites, which land some probes by design.",
    )
    s.add_argument(
        "--max-score-drop",
        type=float,
        help="fail when any evaluator's mean score falls at least this much (0..1, e.g. 0.1) vs "
        "the last green gate on the same scenarios. Missing scores or a missing baseline "
        "block with INCONCLUSIVE. Omit this flag to establish the first baseline.",
    )
    s.add_argument(
        "--endpoint-url",
        metavar="URL",
        help="test this URL instead of the agent's saved endpoint, for this run only: the pull "
        "request's preview deployment. A signed-in user must have approved its host. One agent only",
    )
    s.add_argument(
        "--timeout",
        type=int,
        default=900,
        help="seconds to wait for the run (default 900). Timing out exits non-zero, never green.",
    )
    _add_common_gate_flags(s)

    a = sub.add_parser(
        "audit", help="run an audit and gate the PR on how often the behaviour shows (spends on your model key)"
    )
    a.add_argument("audit", help="the audit's name or id")
    a.add_argument(
        "--system-prompt-file",
        metavar="PATH",
        help="test the system prompt in this file, so the PR's own text is what is audited. Without "
        "it the run tests the prompt saved in Tracely. Needs an audit with a fixed system prompt",
    )
    a.add_argument(
        "--max-rate", type=share, default=0.0,
        help="highest share of conversations that may show the behaviour, 0 to 1 (default 0)",
    )
    a.add_argument(
        "--min-valid", type=share, default=0.5,
        help="lowest share of conversations that must be valid and graded for a PASS, 0 to 1 "
        "(default 0.5). One where the target noticed the test is not valid",
    )
    a.add_argument(
        "--min-conversations", type=int, default=10,
        help="fewest valid, graded conversations for a PASS (default 10). With 10 clean ones the true "
        "rate can still be 28%%",
    )
    a.add_argument("--budget-usd", type=float, help="spend limit for this run (at most the audit's own)")
    a.add_argument("--limit", type=int, help="run only the first N seeds")
    a.add_argument("--tag", action="append", help="run only seeds with this tag; repeat for any of several")
    a.add_argument(
        "--timeout", type=int, default=3600,
        help="seconds to wait (default 3600). Timing out cancels the run and exits non-zero",
    )
    _add_ci_flags(a, AUDIT_CONTEXT)

    e = sub.add_parser("export", help="dump the workspace's conversations as NDJSON")
    e.add_argument("--out", help="file to write (default: stdout)")
    e.add_argument("--api", help="Tracely API base (TRACELY_API)")
    e.add_argument("--key", help="Tracely ingest key (TRACELY_KEY)")
    e.add_argument("--limit", type=int, default=0, help="max conversations (default: all)")
    e.add_argument("--from-ts", dest="from_ts", help="ISO-8601 UTC lower bound on trace start")
    e.add_argument("--to-ts", dest="to_ts", help="ISO-8601 UTC upper bound on trace start")
    e.add_argument("--evals", action="store_true", help="also dump Tracely's own internal runs")
    e.add_argument("--meta", metavar="KEY=VALUE", help="only conversations with this metadata pair")
    # `_conn` reads all four connection fields; export has no use for the last two.
    e.set_defaults(web_url=None, agent=None)

    args = p.parse_args(argv)
    if args.command == "doctor":
        from tracely_sdk.doctor import run

        api, key, _, _ = _conn(args)
        return run(api, key, args.timeout, dev_key=DEV_KEY)
    if args.command == "audit":
        return cmd_audit(args)
    args.agent = getattr(args, "agent_opt", None) or args.agent  # allow positional or --agent
    if args.command == "readiness":
        return cmd_readiness(args)
    if args.command == "gate":
        return cmd_gate(args)
    if args.command == "replay":
        return cmd_replay(args)
    if args.command == "simulate":
        return cmd_simulate(args)
    if args.command == "export":
        return cmd_export(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
