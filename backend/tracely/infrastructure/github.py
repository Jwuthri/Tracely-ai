"""The few GitHub calls a fix needs, and no others.

`_call` admits every read under one repository and four writes: make a tree, make a commit, make a
branch, open a pull request. There is no call that updates a branch, so nothing here can merge,
push to an existing branch or force-push, whatever the token would allow.
"""

from __future__ import annotations

import base64
import re
import time
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from tracely.infrastructure.net import UnsafeURL, assert_public_url

BRANCH_PREFIX = "tracely/fix-"
# GitHub.com's default version, and the only one older Enterprise Server releases accept.
API_VERSION = "2022-11-28"
_WRITES = {"git/trees", "git/commits", "git/refs", "pulls"}
_REPO = re.compile(r"[A-Za-z0-9][\w-]*/(?!\.{1,2}$)[\w.-]+")
_MAX_JSON = 20_000_000


class GitHubError(Exception):
    """A GitHub failure in words the person can act on. `status` is ours, not GitHub's."""

    def __init__(self, message: str, status: int = 502, code: int = 0) -> None:
        super().__init__(message)
        self.status = status
        self.code = code  # what GitHub answered; 0 = no answer


def clean_repo(repo: str) -> str:
    repo = repo.strip().removesuffix(".git")
    if not _REPO.fullmatch(repo):
        raise GitHubError("Enter the repository as owner/name.", 400)
    return repo


def clean_host(host: str) -> str:
    """The GitHub address as `https://host[:port]`. Blank means github.com."""
    host = (host or "").strip().rstrip("/") or "https://github.com"
    parts = urlsplit(host if "://" in host else f"https://{host}")
    from tracely.config import settings

    if parts.scheme != "https" and not settings.private_urls_allowed:
        raise GitHubError("The GitHub address must start with https://.", 400)
    if parts.path or parts.query or parts.fragment or parts.username or not parts.hostname:
        raise GitHubError("Enter only the GitHub address, such as https://github.example.com.", 400)
    url = f"{parts.scheme}://{parts.netloc}".lower()
    _check(url)
    return url


def _check(url: str) -> None:
    try:
        assert_public_url(url)
    except (UnsafeURL, ValueError) as exc:
        raise GitHubError(f"That GitHub address can't be used: {exc}.", 400) from None


def _api(host: str) -> str:
    name = urlsplit(host).netloc
    if name in ("github.com", "www.github.com"):
        return "https://api.github.com"
    if name.endswith(".ghe.com"):  # Enterprise Cloud with data residency
        return f"https://api.{name}"
    return f"{host}/api/v3"


class GitHub:
    def __init__(self, host: str, repo: str, token: str) -> None:
        self.host, self.repo, self.token = host, repo, token
        self.expires = ""

    def _call(
        self, method: str, path: str, *, body: dict | None = None, params: dict | None = None
    ) -> Any:
        if method != "GET" and not (method == "POST" and path in _WRITES):
            raise RuntimeError(f"Tracely never sends {method} {path} to GitHub")
        url = f"{_api(self.host)}/repos/{self.repo}" + (f"/{path}" if path else "")
        _check(url)  # again on every request: the name may resolve elsewhere than when it was saved
        try:
            # No redirects: one would carry the token to an address nobody checked.
            r = httpx.request(
                method, url, json=body, params=params, timeout=30, follow_redirects=False,
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": API_VERSION,
                    "User-Agent": "tracely",
                },
            )  # fmt: skip
        except (httpx.HTTPError, UnicodeEncodeError):
            raise GitHubError("GitHub did not answer. Try again.") from None
        self.expires = r.headers.get("github-authentication-token-expiration", self.expires)
        if r.status_code >= 300:
            raise self._error(r)
        if len(r.content) > _MAX_JSON:
            raise GitHubError("GitHub's answer is too large. Link a narrower path.", 409)
        try:
            return r.json()
        except ValueError:
            raise GitHubError("GitHub sent an answer Tracely could not read.") from None

    def _error(self, r: httpx.Response) -> GitHubError:
        code = r.status_code
        limited = r.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in r.headers
        if code == 429 or (code == 403 and (limited or "rate limit" in r.text.lower())):
            return GitHubError(f"GitHub's rate limit was reached. Try again {_wait(r)}.", 429, code)
        if code == 401:
            return GitHubError(
                "GitHub rejected the token. It may have expired or been revoked. An owner or admin "
                "can connect the repository again in Settings.", 409, code)  # fmt: skip
        if code == 403:
            return GitHubError(
                "The token isn't allowed to do this. It needs Contents and Pull requests set to "
                "Read and write on this repository, and any organization approval.", 409, code)  # fmt: skip
        if code == 404:
            return GitHubError(
                f"GitHub can't find this in {self.repo}. Check the repository name and that the "
                "token includes it.", 409, code)  # fmt: skip
        if code < 400:
            return GitHubError(f"{self.repo} was renamed or moved. Connect it again.", 409, code)
        if code in (409, 422):
            try:
                data = r.json()
                errors = [e.get("message") or "" for e in data.get("errors") or [] if isinstance(e, dict)]
                why = "; ".join(filter(None, [data.get("message") or "", *errors]))[:300]
            except (ValueError, AttributeError):
                why = ""
            return GitHubError(f"GitHub refused the change: {why or 'no reason given'}", 409, code)
        return GitHubError(f"GitHub is having trouble (HTTP {code}). Try again.", 502, code)

    def _find(self, path: str, **kw: Any) -> Any:
        try:
            return self._call("GET", path, **kw)
        except GitHubError as exc:
            if exc.code == 404:
                return None
            raise

    # ── reads ────────────────────────────────────────────────────────────────

    def default_branch(self) -> tuple[str, str]:
        """(name, commit) the repository's default branch points at right now."""
        repo = self._call("GET", "")
        if repo.get("archived") or repo.get("disabled"):
            raise GitHubError(f"{self.repo} is archived, so it can't take a pull request.", 409)
        name = repo["default_branch"]
        sha = self.branch(name)
        if not sha:
            raise GitHubError(f"{self.repo} has no commits on {name}.", 409)
        return name, sha

    def branch(self, name: str) -> str | None:
        ref = self._find(f"git/ref/heads/{quote(name)}")
        # An older Enterprise Server answers a prefix match with a list.
        return ref["object"]["sha"] if isinstance(ref, dict) else None

    def files(self, commit: str, root: str) -> tuple[str, dict[str, dict]]:
        """The commit's tree, and every ordinary file under `root` as path → {sha, mode, size}.
        Symbolic links and submodules are left out: writing to one changes a place we never
        checked."""
        top = self._call("GET", f"git/commits/{commit}")["tree"]["sha"]
        sha, prefix = top, ""
        parts = root.split("/") if root else []
        for i, part in enumerate(parts):
            rows = self._call("GET", f"git/trees/{sha}")["tree"]
            hit = next((e for e in rows if e["path"] == part), None)
            if hit and hit["type"] == "blob" and i == len(parts) - 1 and _plain(hit):
                return top, {root: hit}
            if not hit or hit["type"] != "tree":
                raise GitHubError(f"{root!r} isn't a folder or file in {self.repo}.", 409)
            sha, prefix = hit["sha"], f"{prefix}{part}/"
        data = self._call("GET", f"git/trees/{sha}", params={"recursive": "1"})
        if data.get("truncated"):
            raise GitHubError("The repository is too large to list. Link a narrower path.", 409)
        return top, {prefix + e["path"]: e for e in data["tree"] if _plain(e)}

    def text(self, sha: str) -> str | None:
        """A file's text, or None when it isn't UTF-8."""
        blob = self._call("GET", f"git/blobs/{sha}")
        try:
            return base64.b64decode(blob["content"]).decode("utf-8")
        except ValueError:
            return None

    def pull(self, number: int) -> dict:
        return self._call("GET", f"pulls/{int(number)}")

    def pull_from(self, branch: str) -> dict | None:
        """The pull request already opened from `branch`, whatever its state."""
        owner = self.repo.split("/")[0]
        rows = self._call("GET", "pulls", params={"head": f"{owner}:{branch}", "state": "all"})
        # Checked here too: GitHub ignores a `head` filter it can't read and lists everything.
        return next((p for p in rows if p["head"]["ref"] == branch), None)

    # ── writes ───────────────────────────────────────────────────────────────

    def commit(self, parent: str, tree: str, files: list[dict], message: str) -> str:
        entries = [
            {"path": f["path"], "mode": f["mode"], "type": "blob", "content": f["content"]}
            for f in files
        ]
        made = self._call("POST", "git/trees", body={"base_tree": tree, "tree": entries})
        return self._call(
            "POST", "git/commits", body={"message": message, "tree": made["sha"], "parents": [parent]}
        )["sha"]

    def create_branch(self, name: str, sha: str) -> None:
        if not name.startswith(BRANCH_PREFIX):
            raise RuntimeError("Tracely only creates its own branches")
        self._call("POST", "git/refs", body={"ref": f"refs/heads/{name}", "sha": sha})

    def open_draft(self, branch: str, base: str, title: str, body: str) -> dict:
        return self._call(
            "POST", "pulls",
            body={"title": title, "body": body, "head": branch, "base": base, "draft": True},
        )  # fmt: skip


def _plain(entry: dict) -> bool:
    return entry["type"] == "blob" and entry["mode"] in ("100644", "100755")


def _wait(r: httpx.Response) -> str:
    try:
        seconds = int(r.headers.get("retry-after") or int(r.headers["x-ratelimit-reset"]) - time.time())
    except (KeyError, ValueError):
        return "in a few minutes"
    return f"in about {max(1, round(seconds / 60))} min"
