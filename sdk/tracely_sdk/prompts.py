"""Fetch a saved prompt by name, and fill in its `{{variables}}`.

    import tracely_sdk as tracely

    prompt = tracely.get_prompt("support-reply")             # the `production` label
    with tracely.trace(agent="support", **prompt.metadata):  # links the trace to this version
        client.chat.completions.create(
            model=prompt.model, messages=prompt.compile(question=question))

A fetched prompt is kept for `ttl` seconds. When Tracely can't be reached after that, the last good
copy is served, from memory or from disk, so a Tracely outage never stops your application.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tracely_sdk import export

log = logging.getLogger("tracely")

_VARIABLE = re.compile(r"{{\s*([A-Za-z_][A-Za-z0-9_]*)\s*}}")
_TIMEOUT_S = 5
# After a failed refresh the stale copy is served for this long before the next attempt: without
# it every call during an outage would wait for the timeout again.
_RETRY_S = 30


def variables(messages: list[dict]) -> list[str]:
    """The `{{names}}` used in the messages, in order of first use."""
    found = (n for m in messages for n in _VARIABLE.findall(m.get("content") or ""))
    return list(dict.fromkeys(found))


def render(messages: list[dict], values: dict[str, Any]) -> list[dict]:
    """The messages with every `{{name}}` replaced. Values go in once, as they are: a value that
    itself contains `{{x}}` is not expanded. Raises ValueError naming any missing variable."""
    missing = [n for n in variables(messages) if n not in values]
    if missing:
        raise ValueError("Missing prompt variables: " + ", ".join(missing))

    def text(match: re.Match) -> str:
        value = values[match.group(1)]
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)

    return [
        {**m, "content": _VARIABLE.sub(text, m["content"])} if m.get("content") else dict(m)
        for m in messages
    ]


@dataclass(frozen=True)
class Prompt:
    """One immutable version of a prompt. `stale` is True when Tracely could not be reached and
    this is the last good copy."""

    name: str
    version: int
    messages: list[dict]
    model: str = ""
    settings: dict[str, Any] = field(default_factory=dict)
    tools: list[dict] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    stale: bool = False

    @property
    def variables(self) -> list[str]:
        return variables(self.messages)

    def compile(self, **values: Any) -> list[dict]:
        """The messages with the variables filled in, ready for a chat-completions call."""
        return render(self.messages, values)

    @property
    def metadata(self) -> dict[str, Any]:
        """Pass to `tracely.trace(**prompt.metadata)` to link the trace to this version."""
        return {"prompt_name": self.name, "prompt_version": self.version}


_cache: dict[tuple, tuple[float, dict]] = {}  # key -> (fresh until, body)
_lock = threading.Lock()


def _disk_path(key: tuple) -> Path | None:
    """Where the last good copy is kept. `TRACELY_PROMPT_CACHE` names another folder; empty turns
    the disk copy off. The file name hashes the key, so two workspaces never share a copy."""
    folder = os.environ.get("TRACELY_PROMPT_CACHE", str(Path.home() / ".cache" / "tracely" / "prompts"))
    if not folder:
        return None
    return Path(folder) / (hashlib.sha256(json.dumps(key).encode()).hexdigest() + ".json")


def _save(key: tuple, body: dict) -> None:
    try:
        path = _disk_path(key)
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Atomic, and readable by this user only (mkstemp is 0600): a prompt can be confidential.
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(body, f)
        os.replace(tmp, path)
    except (OSError, RuntimeError) as exc:  # a read-only container still has the memory copy
        log.debug("tracely: could not keep a prompt copy on disk: %s", exc)


def _load(key: tuple) -> dict | None:
    try:
        path = _disk_path(key)
        return json.loads(path.read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError, RuntimeError):
        return None


def _fetch(base: str, token: str, name: str, label: str | None, version: int | None) -> dict:
    query = {"version": version} if version is not None else {"label": label}
    url = f"{base}/api/prompts/{urllib.parse.quote(name, safe='')}?{urllib.parse.urlencode(query)}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as r:
        return json.loads(r.read())


def _unavailable(exc: Exception) -> bool:
    """A problem on Tracely's side or on the way there. A 4xx is an answer (no such prompt, a
    revoked key) and is raised, never hidden behind an old copy."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500 or exc.code in (408, 429)
    return True


def get_prompt(
    name: str,
    *,
    label: str | None = None,
    version: int | None = None,
    ttl: float = 60,
    api: str | None = None,
    key: str | None = None,
) -> Prompt:
    """Fetch a prompt by label (`production` when neither is given) or by exact version. An
    ingest key is enough.

    Cached for `ttl` seconds; a pinned version never changes, so it is fetched once. Raises
    LookupError when Tracely answers that the prompt, label or version does not exist, and the
    network error when Tracely is unreachable and no copy was ever fetched on this machine."""
    if label is not None and version is not None:
        raise ValueError("Pass label or version, not both")
    if version is None:
        label = label or "production"
    base = (api or export._conn.get("api") or os.environ.get("TRACELY_API") or "http://localhost:8000").rstrip("/")
    token = (key or export._conn.get("key") or os.environ.get("TRACELY_KEY") or "tracely_dev_key").strip()
    # The key itself never reaches the disk, only its hash inside the file name.
    slot = (base, hashlib.sha256(token.encode()).hexdigest(), name, label, version)
    with _lock:
        hit = _cache.get(slot)
    if hit and time.monotonic() < hit[0]:
        return _prompt(hit[1])
    try:
        body = _fetch(base, token, name, label, version)
    except (OSError, ValueError) as exc:  # URLError, HTTPError and timeouts are OSErrors
        if not _unavailable(exc):
            detail = _detail(exc)
            if getattr(exc, "code", 0) == 404:
                raise LookupError(detail) from exc
            raise RuntimeError(f"Tracely refused the prompt request: {detail}") from exc
        body = hit[1] if hit else _load(slot)
        if body is None:
            raise
        log.warning("tracely: could not refresh prompt %r (%s); serving version %s", name, exc, body["version"])
        body = {**body, "stale": True}
        until = time.monotonic() + _RETRY_S
    else:
        _save(slot, body)
        until = float("inf") if version is not None else time.monotonic() + ttl
    with _lock:
        _cache[slot] = (until, body)
    return _prompt(body)


def _detail(exc: Any) -> str:
    try:
        return str(json.loads(exc.read())["detail"])
    except Exception:  # noqa: BLE001 - any unreadable body: fall back to the status line
        return str(exc)


def _prompt(body: dict) -> Prompt:
    # Copied, so a caller that edits the messages cannot change what the next call gets.
    body = json.loads(json.dumps(body))
    return Prompt(**{k: body[k] for k in Prompt.__dataclass_fields__ if k in body})
