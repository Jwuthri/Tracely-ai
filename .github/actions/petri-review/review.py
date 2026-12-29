"""Python standard library only. No checkout, model calls or executable policy fields."""

import base64
import json
import math
import os
import re
import sys
import urllib.request
from pathlib import Path

CHECKS = ("Regression gate", "Paired measurements", "Safety rules", "Workflow coverage")
MARKER = "<!-- tracely-petri-review-v1 -->"
GUARDIAN = "https://api.tracely-ai.com/api/guardian"


def select(entries, files):
    """Directory prefixes end with /. Unmapped or incomplete diffs require every policy."""
    if not isinstance(entries, list) or not 1 <= len(entries) <= 20:
        raise ValueError("Expected 1–20 policies")
    for entry in entries:
        paths = entry["paths"]
        if (
            not isinstance(paths, list)
            or not paths
            or not all(isinstance(p, str) and p.strip() and not p.startswith("/") for p in paths)
        ):
            raise ValueError("Invalid paths")
        if not isinstance(entry["policy"], dict):
            raise ValueError("Invalid policy")
    matched = set()
    for path in files:
        hits = {
            i
            for i, entry in enumerate(entries)
            if any(path.startswith(p) if p.endswith("/") else path == p for p in entry["paths"])
        }
        if not hits:
            return entries
        matched.update(hits)
    return [entry for i, entry in enumerate(entries) if i in matched] or entries


def changed(rows, count):
    if count != len(rows) or not count or count > 3000:
        return []
    paths = set()
    for row in rows:
        paths.add(row["filename"])
        if row.get("status") == "renamed" and not row.get("previous_filename"):
            return []
        if row.get("previous_filename"):
            paths.add(row["previous_filename"])
    return paths if len({r["filename"] for r in rows}) == count else []


def passed(result, sha):
    checks = result.get("checks")
    return (
        result.get("ref") == sha
        and result.get("status") == "READY"
        and isinstance(checks, list)
        and len(checks) == len(CHECKS)
        and {c["name"] for c in checks} == set(CHECKS)
        and all(c.get("passed") is True for c in checks)
    )


def delta(a, b, *, cost=False):
    if any(type(n) not in (int, float) or not math.isfinite(n) or n < 0 for n in (a, b)):
        return "—"
    if cost:
        return f"{100 * (b - a) / a:+.1f}%" if a else "—"
    return f"{b - a:+.0f} ms"


def render(results, sha):
    ok = bool(results) and all(passed(r, sha) for _, r in results)
    lines = [
        MARKER,
        "### Tracely · AI release review",
        f"**{'READY' if ok else 'BLOCKED'}** · `{sha}`",
        "",
        "| Agent | Trials | Newly flagged trials | Unflagged | Audit spend Δ | Median target latency Δ | Review |",
        "|---|---:|---:|---|---:|---:|---|",
    ]
    for i, (policy, result) in enumerate(results, 1):
        if result.get("ref") != sha:
            result = {}
        label = re.sub(r"[^a-zA-Z0-9 .-]", "-", policy["agent"])[:80]
        metrics = result.get("metrics") or {}
        values = ["—"] * 5
        if metrics:
            n = int(metrics["trials"])
            a, b = metrics["baseline"], metrics["candidate"]
            rates = " → ".join(f"{1 - side['flagged'] / n:.1%}" for side in (a, b))
            values = [
                str(n),
                str(int(metrics["new_regressions"])),
                rates,
                delta(a["usd"], b["usd"], cost=True),
                delta(a["latency_ms"], b["latency_ms"]),
            ]
        checks = {c["name"]: c.get("passed") for c in result.get("checks", [])}
        verdict = (
            "Ready"
            if passed(result, sha)
            else ", ".join(name for name in CHECKS if checks.get(name) is not True)
            or "Verify evidence"
        )
        lines.append("| " + " | ".join([f"{i}. {label}", *values, verdict]) + " |")
        ids = [policy.get("audit_id"), result.get("candidate")]
        if all(isinstance(k, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,36}", k) for k in ids):
            values_link = f"https://tracely-ai.com/audits/{ids[0]}/runs/{ids[1]}"
            lines[-1] = lines[-1].replace(f"{i}. {label}", f"{i}. [{label}]({values_link})", 1)
    lines += [
        "",
        "Compared with the previous measured deployment. Missing or invalid evidence blocks release.",
        "[Review release checks](https://tracely-ai.com/gates?guardian=1) · [Compare fixes](https://tracely-ai.com/audits?tab=findings)",
    ]
    return ok, "\n".join(lines) + "\n"


def request(url, token, body=None, method="GET"):
    req = urllib.request.Request(
        url,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "User-Agent": "tracely-petri-review",
        },
        method=method,
    )
    opener = urllib.request.build_opener(NoRedirect())
    with opener.open(req, timeout=120) as response:
        return json.load(response)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def contract_file(github, sha, path):
    # Read the exact tracked blob. The Contents API may follow symlinks.
    tree = github(f"git/commits/{sha}")["tree"]["sha"]
    parts = path.split("/")
    for i, part in enumerate(parts):
        listing = github(f"git/trees/{tree}")
        if listing.get("truncated"):
            raise ValueError("Incomplete tree")
        item = next(row for row in listing["tree"] if row["path"] == part)
        if i < len(parts) - 1:
            if item["type"] != "tree":
                raise ValueError("Expected directory")
            tree = item["sha"]
    if item["mode"] not in ("100644", "100755") or not 0 < item["size"] <= 100000:
        raise ValueError("Expected plain JSON file")
    blob = github(f"git/blobs/{item['sha']}")
    if blob["encoding"] != "base64":
        raise ValueError("Invalid contract encoding")
    return base64.b64decode(blob["content"]).decode()


def check_contracts(github, token, paths, base, head):
    if not isinstance(paths, list) or len(paths) > 5:
        raise ValueError("Expected up to five contracts")
    ok = True
    lines = []
    for i, path in enumerate(paths, 1):
        if not re.fullmatch(
            r"[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+){0,7}\.json", path
        ) or ".." in path.split("/"):
            raise ValueError("Invalid contract path")
        try:
            payload = {
                "baseline": contract_file(github, base, path),
                "candidate": contract_file(github, head, path),
            }
            result = request(
                "https://api.tracely-ai.com/api/tool-contracts", token, payload, "POST"
            )
            rows = result["changes"]
            if not isinstance(rows, list) or not all(
                type(result[k]) is int and result[k] > 0 for k in ("baseline", "candidate")
            ):
                raise ValueError("Invalid contract result")
            blocked = sum(row["blocking"] is not False for row in rows)
            if result["blocking"] is not bool(blocked):
                raise ValueError("Inconsistent contract result")
            ok = ok and not blocked
            message = f"{blocked} blocking, {len(rows) - blocked} advisory"
        except (OSError, ValueError, KeyError, TypeError, StopIteration):
            ok = False
            message = "Unavailable (blocked)"
        lines.append(f"- Contract {i} — {message}")
    return ok, "\n### Tool contracts\n\n" + "\n".join(lines) + "\n" if lines else ""


def main():
    env = os.environ
    if env["GITHUB_EVENT_NAME"] != "pull_request":
        raise ValueError("Pull request required")
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
    repo = env["GITHUB_REPOSITORY"]
    number = int(event["number"])
    head = event["pull_request"]["head"]
    sha = head["sha"]
    if head["repo"]["full_name"] != repo or not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("Same-repository PR required")
    if not env["GH_TOKEN"] or not env["TRACELY_KEY"]:
        raise ValueError("Missing credentials")

    def github(path, *args):
        return request(f"https://api.github.com/repos/{repo}/{path}", env["GH_TOKEN"], *args)

    def current():
        pr = github(f"pulls/{number}")
        if pr["head"]["sha"] != sha or pr["state"] != "open":
            raise ValueError("Stale head")
        return pr

    pr = current()
    count = pr["changed_files"]
    rows = []
    if 0 < count <= 3000:
        for page in range(1, math.ceil(count / 100) + 1):
            rows.extend(github(f"pulls/{number}/files?per_page=100&page={page}"))
    entries = select(json.loads(env["REVIEW_POLICIES"]), changed(rows, count))
    results = []
    for entry in entries:
        policy = entry["policy"]
        try:
            data = request(GUARDIAN, env["TRACELY_KEY"], dict(policy, ref=sha), "POST")
        except (OSError, ValueError):
            data = {}
        results.append((policy, data))
    ok, report = render(results, sha)
    compatible, summary = check_contracts(
        github,
        env["TRACELY_KEY"],
        json.loads(env.get("REVIEW_CONTRACTS", "[]")),
        pr["base"]["sha"],
        sha,
    )
    report += summary
    if not compatible:
        ok = False
        report = report.replace("**READY**", "**BLOCKED**", 1)
    if current()["base"]["sha"] != pr["base"]["sha"]:
        raise ValueError("Base changed")
    with open(env["GITHUB_STEP_SUMMARY"], "a") as out:
        out.write(report)
    if env["REVIEW_COMMENT"] == "true":
        path = f"issues/{number}/comments"
        for page in range(1, 101):
            comments = github(f"{path}?per_page=100&page={page}")
            for c in comments:
                if c["user"]["login"] == "github-actions[bot]" and c["body"].startswith(MARKER):
                    github(f"issues/comments/{int(c['id'])}", {"body": report}, "PATCH")
                    return ok
            if len(comments) < 100:
                github(path, {"body": report}, "POST")
                return ok
        raise ValueError("Too many comments")
    return ok


if __name__ == "__main__":
    try:
        sys.exit(0 if main() else 1)
    except Exception:
        sys.exit(
            "Review unavailable. Verify the trusted policies, PR head, permissions and credentials."
        )
