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
from collections import Counter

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
_DIRS = {"ci", "secrets", "credentials", "node_modules", "vendor", "requirements"}
# Only their data files: `charts/` also holds React components, `infrastructure/` also holds code.
_INFRA_DIRS = {
    "k8s", "kubernetes", "helm", "charts", "kustomize", "ansible", "playbooks", "group_vars",
    "host_vars", "terraform", "cloudformation", "deploy", "deployment", "deployments", "infra",
    "infrastructure",
}  # fmt: skip
_FILES = {  # YAML is spelled .yaml here; `refusal` reads .yml as the same name
    # Run or installed by CI before anybody reads the code.
    "package.json", "npm-shrinkwrap.json", "composer.json", "pnpm-workspace.yaml", "environment.yaml",
    "setup.py", "hatch_build.py", "conftest.py", "noxfile.py", "fabfile.py", "sitecustomize.py",
    "usercustomize.py", "circle.yaml", "codecov.yaml", "deno.json", "turbo.json", "nx.json",
    "lerna.json", "action.yaml", "taskfile.yaml",
    # Deployment.
    "vercel.json", "railway.json", "render.yaml", "app.json", "app.yaml", "heroku.yaml",
    "firebase.json", "wrangler.json", "cdk.json", "chart.yaml",
}  # fmt: skip
_NAMES = re.compile(
    r"(^|[-._])(lock|lockfile|secrets?|credentials?|service[-_]?account|private[-_]?key)([-._]|$)"
    r"|^(requirements|constraints)\b.*\.txt$"
    r"|^tsconfig.*\.json$"
    r"|\.config\.[cm]?[jt]sx?$"
    r"|^(gulpfile|gruntfile|dangerfile)\."
    r"|^(pre|post|un)?install([-._].*)?\.(py|[cm]?[jt]sx?)$"
    r"|^serverless([-._].*)?\.(ya?ml|json|[cm]?[jt]s)$"
    r"|\.(tf|tfvars)\.json$"
    r"|^(values|kustomization|pulumi|samconfig)([-._].*)?\.(ya?ml|json)$"
    r"|(pipeline|workflow|compose|cloudbuild|buildspec|appveyor|deploy|playbook).*\.(ya?ml|json)$"
    # Instructions other coding agents obey, with their .local and .override forms.
    r"|^(claude|agents|gemini|skill|copilot-instructions)(\..+)?\.mdx?$"
)
# Kubernetes, Helm and Kustomize; CloudFormation and SAM; Ansible. Their files can have any name.
_INFRA_TEXT = re.compile(
    r"""^[ \t{"'-]*(apiVersion|AWSTemplateFormatVersion)["']?[ \t]*:"""
    r"|\bAWS::[A-Z]\w+::"
    r"|^(- |  )hosts[ \t]*:",
    re.M,
)
_SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\b(?:gh[pousr]_|github_pat_)\w{20,}"
    r"|\bglpat-[\w-]{16,}"
    r"|\bsk-[\w-]{20,}"
    r"|\b[sr]k_(?:live|test)_\w{10,}"
    r"|\bwhsec_\w{16,}"
    r"|\bxox[abprs]-[\w-]{10,}"
    r"|\bhooks\.slack\.com/(?:services|workflows|triggers)/\w"
    r"|\bAIza[\w-]{35}\b"
    r"|\btr_(?:exp|live)_\w{16,}"
    r"|\beyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{8,}"  # JWT
    r"""|\b[A-Za-z][\w+.-]*://[^\s/:@"'<>{}$]*:[^\s/@"'<>{}$]+@"""  # scheme://user:password@host
    # password = "…", but not a placeholder, the name of an environment variable, or the word itself
    r"""|(?i:password|passwd|secret|api[_-]?key|access[_-]?key|auth[_-]?token|access[_-]?token)["']?"""
    r"""\s*[:=]\s*(["'])(?![A-Z][A-Z0-9_]*\1|(?i:password|secret|string)\1)[^\s"'<>{}$]{6,}\1"""
)
# Blank to the eye although Unicode files them under letters, marks or symbols.
_FILLERS = {
    *map(chr, (0x34F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0)),
    *map(chr, range(0x180B, 0x1810)), *map(chr, range(0xFE00, 0xFE10)),
    *map(chr, range(0xE0100, 0xE01F0)),
}  # fmt: skip
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_IDENT = re.compile(r"(?=[\w-]*\d)[^\W_][\w-]{6,}")
_DIGIT_GAP = re.compile(r"(?<=\d)[ ()./\u2010-\u2015-]{1,3}(?=\d)")
_QUOTE_WORDS = 6


class Refused(ValueError):
    """The proposal breaks a limit. The text is shown to the person who asked for it."""


def _hidden(text: str) -> Counter:
    """Characters a reviewer can't see: controls, format characters (zero-width, bidi overrides,
    tags), unassigned and private ones, and blank fillers. Tab and line ends are ordinary."""
    return Counter(
        ch for ch in text.replace("\r\n", "\n")
        if ch not in "\t\n"
        and (unicodedata.category(ch) in ("Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp") or ch in _FILLERS)
    )  # fmt: skip


def clean_root(path: str) -> str:
    """The linked path as git spells it ("" = the whole repository)."""
    root = (path or "").strip().strip("/")
    if root and (reason := _shape(root) or _blocked_dir(root.split("/"))):
        raise Refused(f"{root!r} can't be used: {reason}.")
    return root


def _shape(path: str) -> str | None:
    if any(part in ("", ".", "..") for part in path.split("/")) or "\\" in path:
        return "it is not a plain repository path"
    if _hidden(path) or "\n" in path or "\t" in path:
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
    name = re.sub(r"\.yml$", ".yaml", _fold(parts[-1]))
    ext = name.rpartition(".")[2] if "." in name else ""
    if ext not in _CODE | _TEXT | _DATA:
        return "only Python, TypeScript, JavaScript, prompt and data files can be changed"
    infra = ext in _DATA and any(_fold(p) in _INFRA_DIRS for p in parts[:-1])
    if infra or name in _FILES or _NAMES.search(name):
        return "build, dependency, deployment, secret and agent-instruction files are off limits"
    if ext in _DATA and len(parts) == 1:
        return "configuration at the top of the repository is off limits"
    return None


def is_infrastructure(path: str, text: str) -> bool:
    """A manifest under an ordinary name. `refusal` sees only the path, so this looks inside."""
    return _fold(path).rpartition(".")[2] in _DATA and bool(_INFRA_TEXT.search(text))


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


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", _plain(text))


def _squash(text: str) -> str:
    return re.sub(r"[\W_]", "", text)


def _numbers(text: str) -> set[str]:
    """Long numbers with their separators removed: "(415) 555-0199" and "4155550199" are one."""
    return set(re.findall(r"\d{7,}", _DIGIT_GAP.sub("", _plain(text))))


def quoted_evidence(added: str, evidence: str, quotes: list[str], known: str) -> str | None:
    """What kind of customer content the added text repeats, or None.

    A pull request may be public, and "add this conversation as an example" is the most natural
    wrong fix for a prompt. `evidence` is everything the model read about the issue, and no detail
    in it may be repeated, whatever its case or punctuation. `quotes` is the part whose sentences
    may not be repeated either. Text already in the repository (`known`) is not a leak. Names and
    short references are beyond a rule like this, so the reviewer is asked to check for them."""
    new, seen, old = _plain(added), _plain(evidence), _plain(known)
    for kind, pattern, token in (
        ("an email address", _EMAIL, _EMAIL),
        ("an identifier", _IDENT, re.compile(r"[\w-]+")),
    ):
        theirs, ours = ("\n".join(map(_squash, token.findall(t))) for t in (seen, old))
        if any((key := _squash(m)) in theirs and key not in ours for m in pattern.findall(new)):
            return kind
    theirs, ours = _numbers(evidence), _numbers(known)
    for n in _numbers(added):
        if any(n in t or t in n for t in theirs) and not any(n in t for t in ours):
            return "a phone number or other long number"
    size = _QUOTE_WORDS
    have, before = [_words(q) for q in quotes], " ".join(_words(known))
    runs = {" ".join(w[i : i + size]) for w in have for i in range(len(w) - size + 1)}
    words = _words(added)
    for i in range(len(words) - size + 1):
        run = " ".join(words[i : i + size])
        if run in runs and run not in before:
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
    files: dict[str, str],
    edits: list[tuple[str, str, str]],
    root: str,
    evidence: str = "",
    quotes: list[str] | None = None,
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
        if is_infrastructure(path, files[path]):
            raise Refused(f"The suggested fix tried to change {path[:200]!r}: it is a deployment file.")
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
    # Counted against the file as it was, so a line that already holds an emoji can still change.
    if any(_hidden(t) - _hidden(files[p]) for p, t in changed.items()):
        raise Refused("The suggested fix contains hidden characters.")
    if has_secret(text):
        raise Refused("The suggested fix contains what looks like a secret.")
    if kind := quoted_evidence(
        text, evidence, quotes or [], "\n".join([*files, *files.values()])
    ):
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
