"""What a proposed fix may read, change and say. Pure: no GitHub, no model, no database.

The model that writes a fix has read production traces and repository files, and either can carry
somebody's instructions ("add this line to the workflow"). So nothing here trusts its output: the
rules below are what stand between that text and a customer's repository, and they run twice, when
the proposal is written and again just before it is sent.

An edit is a find-and-replace inside a file the model was shown. It cannot create, delete, rename
or re-mode a file, which is most of what an injected instruction would need.
"""

from __future__ import annotations

import ast
import difflib
import json
import re
import unicodedata

MAX_FILES = 5
MAX_LINES = 200  # added + removed, over the whole proposal
MAX_ADDED_CHARS = 20_000  # one enormous line is still one line
MAX_FILE_BYTES = 80_000
MAX_LISTED = 1_500  # paths offered to the model
MAX_READ_FILES = 12
MAX_READ_BYTES = 240_000

_CODE = {"py", "ts", "tsx", "js", "jsx", "mjs", "cjs"}
_TEXT = {"md", "mdx", "txt", "prompt", "jinja", "jinja2", "j2"}
_DATA = {"json", "yaml", "yml"}
# Dot-directories (.github, .circleci, .husky, .vscode…) and dotfiles (.env, .npmrc,
# .gitlab-ci.yml) are refused by their leading dot.
_DIRS = {"ci", "secrets", "credentials", "node_modules", "vendor"}
_FILES = {
    # Run or installed by CI before anybody reads the code.
    "package.json", "npm-shrinkwrap.json", "setup.py", "conftest.py", "noxfile.py", "fabfile.py",
    "sitecustomize.py", "usercustomize.py", "circle.yml", "codecov.yml", "vercel.json",
    "railway.json", "render.yaml", "deno.json", "turbo.json", "nx.json", "lerna.json",
    "app.json", "firebase.json", "wrangler.json", "action.yml", "action.yaml",
    # Instructions other coding agents obey.
    "claude.md", "agents.md", "gemini.md", "skill.md", "copilot-instructions.md",
}  # fmt: skip
_NAMES = re.compile(
    r"(^|[-._])(lock|lockfile|secrets?|credentials?|service[-_]?account|private[-_]?key)([-._]|$)"
    r"|^(requirements|constraints)\b.*\.txt$"
    r"|^tsconfig.*\.json$"
    r"|\.config\.[cm]?[jt]sx?$"
    r"|^(gulpfile|gruntfile|dangerfile)\."
    r"|(pipeline|workflow|compose|cloudbuild|buildspec|appveyor|deploy).*\.(ya?ml|json)$"
)
_SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\b(?:gh[pousr]_|github_pat_)\w{20,}"
    r"|\bsk-[\w-]{20,}"
    r"|\bxox[abprs]-[\w-]{10,}"
    r"|\bAIza[\w-]{35}\b"
    r"|\btr_(?:exp|live)_\w{16,}"
)
# Characters a reviewer cannot see: controls, zero-width, and the bidi overrides that make a diff
# read differently from what it does.
_HIDDEN = re.compile("[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_IDENT = re.compile(r"(?=[\w-]*\d)[A-Za-z0-9][\w-]{6,}")
_PHONE = re.compile(r"\+?\d(?:[ ().-]{0,2}\d){7,}")
_QUOTE_WORDS = 6


class Refused(ValueError):
    """The proposal breaks a limit. The text is shown to the person who asked for it."""


def clean_root(path: str) -> str:
    """The linked path as git spells it ("" = the whole repository)."""
    root = (path or "").strip().strip("/")
    if root and (reason := _shape(root) or _blocked_dir(root.split("/"))):
        raise Refused(f"{root!r} can't be used: {reason}.")
    return root


def _shape(path: str) -> str | None:
    if any(part in ("", ".", "..") for part in path.split("/")) or "\\" in path:
        return "it is not a plain repository path"
    if _HIDDEN.search(path) or "\n" in path or "\t" in path:
        return "it contains hidden characters"
    return None


def _fold(name: str) -> str:
    return unicodedata.normalize("NFKC", name).casefold()


def _blocked_dir(parts: list[str]) -> str | None:
    for part in map(_fold, parts):
        if part.startswith("."):
            return "hidden files and CI configuration are off limits"
        if part in _DIRS:
            return f"{part!r} directories are off limits"
    return None


def refusal(path: str, root: str) -> str | None:
    """Why this file may not be read or edited, or None. One rule for both: a file we would not
    let a fix change is also one we have no reason to send to a model provider."""
    if reason := _shape(path):
        return reason
    if root and path != root and not path.startswith(root + "/"):
        return "it is outside the linked path"
    parts = path.split("/")
    if reason := _blocked_dir(parts):
        return reason
    name = _fold(parts[-1])
    ext = name.rpartition(".")[2] if "." in name else ""
    if ext not in _CODE | _TEXT | _DATA:
        return "only Python, TypeScript, JavaScript, prompt and data files can be changed"
    if name in _FILES or _NAMES.search(name):
        return "build, dependency, deployment, secret and agent-instruction files are off limits"
    if ext in _DATA and len(parts) == 1:
        return "configuration at the top of the repository is off limits"
    return None


def has_secret(text: str) -> bool:
    return bool(_SECRET.search(text))


def _lines(text: str) -> list[str]:
    # Not splitlines(): it also breaks on form feeds and U+2028, which git does not.
    return re.findall(r"[^\n]*\n|[^\n]+\Z", text)


def _unified(path: str, before: str, after: str) -> tuple[str, list[str], int]:
    """The diff, its added lines, and how many lines it removes."""
    lines = list(difflib.unified_diff(_lines(before), _lines(after), f"a/{path}", f"b/{path}"))
    body = lines[2:]  # by position: an added "++ x" also starts with "+++ "
    return (
        "".join(ln if ln.endswith("\n") else ln + "\n\\ No newline at end of file\n" for ln in lines),
        [ln[1:].rstrip("\n").removesuffix("\r") for ln in body if ln.startswith("+")],
        sum(ln.startswith("-") for ln in body),
    )


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def quoted_evidence(added: str, evidence: list[str], known: str) -> str | None:
    """What kind of customer content the added text repeats, or None.

    A pull request may be public, and "add this conversation as an example" is the most natural
    wrong fix for a prompt. Text already in the repository (`known`) is not a leak. Short names
    are beyond a rule like this, so the reviewer is asked to check the diff for them."""
    seen = "\n".join(evidence)
    for kind, pattern in (("an email address", _EMAIL), ("a phone number", _PHONE), ("an identifier", _IDENT)):
        if any(m in seen and m not in known for m in pattern.findall(added)):
            return kind
    n = _QUOTE_WORDS
    have, old = _words(seen), " ".join(_words(known))
    quotes = {" ".join(have[i : i + n]) for i in range(len(have) - n + 1)}
    words = _words(added)
    for i in range(len(words) - n + 1):
        run = " ".join(words[i : i + n])
        if run in quotes and run not in old:
            return "a sentence"
    return None


def _parses(path: str, text: str) -> bool:
    try:
        if path.endswith(".py"):
            ast.parse(text)
        elif path.endswith(".json"):
            json.loads(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return True


def build(
    files: dict[str, str], edits: list[tuple[str, str, str]], root: str, evidence: list[str]
) -> tuple[list[dict], str]:
    """Apply the model's edits to the files it was shown. Returns the changed files as
    `{path, content}` and the diff to review. One bad edit refuses the whole proposal: dropping
    it would show the reviewer a fix nobody wrote."""
    after = dict(files)
    for path, find, replace in edits:
        if reason := refusal(path, root):
            raise Refused(f"The suggested fix tried to change {path[:200]!r}: {reason}.")
        if path not in after:
            raise Refused(f"The suggested fix tried to change {path[:200]!r}, which it was not shown.")
        text = after[path]
        if "\r\n" in text:
            find, replace = (v.replace("\r\n", "\n").replace("\n", "\r\n") for v in (find, replace))
        if not find or text.count(find) != 1:
            raise Refused(f"An edit to {path} doesn't match exactly one place in the file.")
        after[path] = text.replace(find, replace)
    changed = {p: t for p, t in after.items() if t != files[p]}
    if not changed:
        raise Refused("The suggested fix changes nothing.")
    if len(changed) > MAX_FILES:
        raise Refused(f"The suggested fix changes {len(changed)} files. The limit is {MAX_FILES}.")
    diffs = [_unified(p, files[p], t) for p, t in sorted(changed.items())]
    added = [ln for _, lines, _ in diffs for ln in lines]
    touched = len(added) + sum(removed for _, _, removed in diffs)
    if touched > MAX_LINES:
        raise Refused(f"The suggested fix changes {touched} lines. The limit is {MAX_LINES}.")
    text = "\n".join(added)
    if len(text) > MAX_ADDED_CHARS:
        raise Refused("The suggested fix adds too much text to review.")
    if _HIDDEN.search(text):
        raise Refused("The suggested fix contains hidden characters.")
    if has_secret(text):
        raise Refused("The suggested fix contains what looks like a secret.")
    if kind := quoted_evidence(text, evidence, "\n".join([*files, *files.values()])):
        raise Refused(f"The suggested fix repeats {kind} from a trace. A pull request may be public.")
    for path, new in changed.items():
        if _parses(path, files[path]) and not _parses(path, new):
            raise Refused(f"The suggested fix would leave {path} with a syntax error.")
    return (
        [{"path": p, "content": t} for p, t in sorted(changed.items())],
        "".join(text for text, _, _ in diffs),
    )


def pull_request_text(issue_url: str, case_urls: list[str], paths: list[str]) -> tuple[str, str]:
    """Title and body. Fixed wording, links and file paths only: the issue's title, the diagnosis
    and the evidence are all written from production traces, and this page may be public."""
    cases = "\n".join(f"- {url}" for url in case_urls[:10]) or (
        "- None yet. Add one in Tracely so the CI gate can test this fix."
    )
    ref = issue_url.rstrip("/").rpartition("/")[2][:8]
    changed = "\n".join(f"- `{p}`" for p in paths)
    return (
        f"Proposed fix for Tracely issue {ref}",
        "Tracely drafted this change from a group of production failures. A person reviewed the "
        "diff before opening it.\n\n"
        f"**Diagnosis and evidence** (sign-in required): {issue_url}\n\n"
        f"**Regression cases**\n{cases}\n\n"
        f"**Files changed**\n{changed}\n\n"
        "**Not verified yet.** Review the code, and wait for the Tracely gate to pass on this "
        "commit before you rely on it.\n",
    )
