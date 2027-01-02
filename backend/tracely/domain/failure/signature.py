"""Deterministic mechanism, path and evaluator features for online issue assignment."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from math import sqrt

from tracely.domain.traces.spans import failure_facts

_MASK_PATTERNS = [
    (re.compile(r"\b[0-9a-f]{8,}\b", re.I), "<id>"),  # hex/uuids
    (re.compile(r"\b\d+(\.\d+)?\b"), "<n>"),  # numbers
    (re.compile(r"'[^']*'|\"[^\"]*\""), "<*>"),  # quoted strings
]
_WS = re.compile(r"\s+")

# Above this text similarity, two failures are the same issue no matter which evaluators
# tripped — a pydantic error captured by the outcome check on one trace and by a judge on the
# next must not become two clusters. Below it, a disjoint failed-evaluator set keeps genuinely
# different failure modes apart even when their wording overlaps.
_TEXT_MATCH_OVERRIDE = 0.9

# Dropped before comparing two failure texts: grammar glue plus the words every judge comment
# repeats ("the agent response ..."). Negations are deliberately KEPT — "helpful" and "not
# helpful" must not look alike. Whatever survives is the distinguishing content.
_BOILERPLATE = frozenset(
    """a an the this that these those it its is are was were be been being do does did doing
    of to for and or as in on at by with from into about there here which who whom what when
    have has had only just any some such
    agent response responses answer answers reply replies output outputs result results user
    users assistant model llm trace run turn span message messages provide provides provided
    """.split()
)
_WORD = re.compile(r"[a-z]+")

# Recognized evaluator score names -> human-readable taxonomy. Anything else falls back to
# the generic "execution: error" bucket.
_TAXONOMY = {
    "tracely.run.tool_consistency": "execution: tool not executed",
    "tracely.tool.success": "execution: tool error",
    "tracely.run.quality": "output: low quality",
    "tracely.run.latency_ms": "performance: latency",
    "tracely.run.outcome": "execution: error",
}


def mask(text: str) -> str:
    """Strip volatile bits so failures with the same shape but different ids/values collapse.
    Whitespace is collapsed too — a traceback rendered with `\\n` vs spaces is the same failure."""
    out = text
    for pat, repl in _MASK_PATTERNS:
        out = pat.sub(repl, out)
    return _WS.sub(" ", out).strip()


def tokens(text: str) -> frozenset[str]:
    """Content words of a failure text — lowercased, boilerplate and 1-char noise removed."""
    return frozenset(w for w in _WORD.findall(text.lower()) if len(w) > 1 and w not in _BOILERPLATE)


def similarity(a: frozenset[str], b: frozenset[str]) -> float:
    """Jaccard overlap of two token sets. Jaccard (not containment) on purpose: containment
    merges any short failure into a longer unrelated one that happens to include its words."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def eval_part(signature: str) -> str:
    """The failed-evaluator half of a signature string — the merge gate for dissimilar text."""
    return signature.split(" ## ", 1)[0]


def eval_names(signature: str) -> frozenset[str]:
    """The failed-evaluator names of a signature, as a set. Empty for signatures that carry no
    evaluator half (the synthesized ones on embedding clusters)."""
    return frozenset(n for n in eval_part(signature).split(" || ") if n)


def text_part(signature: str) -> str:
    """The failure-text half of a signature string — what gets compared for similarity."""
    return signature.split(" ## ", 1)[-1]


@dataclass(frozen=True, slots=True)
class FailureSignature:
    """The computed signature for a failing trace.

    `signature` is the raw masked text (a serialization of failed-eval names + masked errors).
    `key` is its sha256 prefix — the stable cluster_key. `label` is a short human-readable
    summary of the failure mode. `taxonomy` is the high-level bucket the UI groups by.
    """

    signature: str
    key: str
    label: str
    taxonomy: str

    def score(self, other_signature: str) -> float:
        """Conflicting mechanisms veto even a perfect lexical match."""
        mine, path, words = features(self.signature)
        theirs, other_path, other_words = features(other_signature)
        if mine != theirs:
            return 0.0
        lexical = similarity(words, other_words)
        a, b = eval_names(self.signature), eval_names(other_signature)
        if lexical < _TEXT_MATCH_OVERRIDE and a and b and a.isdisjoint(b):
            return 0.0
        if not lexical and mine and not (words or other_words):
            lexical = 1.0
        if path and other_path and set(path).isdisjoint(other_path):
            return 0.0
        if path or other_path:
            # Penalize different call order, even when the set of tools is identical.
            def edges(p):
                return frozenset(zip(("", *p), p))

            return lexical * (0.75 + 0.25 * similarity(edges(path), edges(other_path)))
        return lexical

    def matches(self, other_signature: str, threshold: float) -> bool:
        score = self.score(other_signature)
        return score > 0 and score >= threshold

    @classmethod
    def compute(cls, eval_failures, spans: list[dict]) -> "FailureSignature":
        failed = sorted({f.name for f in eval_failures})
        errors = [s for s in spans if s.get("level") == "ERROR"]
        messages = [s["status_message"] for s in errors if s.get("status_message")]
        comments = [f.comment for f in eval_failures if f.comment]
        raw = " ".join(messages or comments)
        anchors = set()
        for code in re.findall(
            r"\b(?:https?(?:/[\d.]+)?|status(?:[_ ]?code)?|returned)\s*[:=]?\s*([45]\d{2})\b", raw, re.I
        ):
            anchors.add("HTTP " + code)
        # HTTP clients often emit only the status and reason phrase.
        for code in re.findall(
            r"\b([45]\d{2})\s+(?:unauthorized|forbidden|not found|bad request|conflict|too many requests|internal server error|bad gateway|service unavailable|gateway timeout)\b",
            raw,
            re.I,
        ):
            anchors.add("HTTP " + code)
        for exc in re.findall(r"\b[A-Z]\w*(?:Error|Exception)\b", raw):
            anchors.add(exc)
        for tool in re.findall(r"""\btool(?: call)?\s+['"\x60]([\w.:-]+)['"\x60]""", raw, re.I):
            anchors.add("tool " + mask(tool)[:80])
        path = [mask(s["name"])[:80] for s in spans if s.get("type") == "TOOL" and s.get("name")]
        for span in errors:
            if span.get("name") and span.get("type") in (None, "TOOL"):
                anchors.add("tool " + mask(span["name"])[:80])
        if spans:
            anchors.update("missing " + mask(t)[:80] for t in failure_facts(spans).missing_tools)
        if not anchors and path and (errors or "tracely.tool.success" in failed):
            anchors.add("tool " + path[-1])
        # A real exception is stronger evidence than accompanying judge prose.
        reasons = sorted({mask(m) for m in messages or comments if m.strip()})
        prefix = ""
        if anchors or path:
            prefix = json.dumps([sorted(anchors), path[-8:]], separators=(",", ":")) + " :: "
        sig = " || ".join(failed) + " ## " + prefix + " || ".join(reasons)
        label = reasons[0] if reasons else (failed[0] if failed else "failure")
        if anchors:
            label = " · ".join(sorted(anchors)) + " — " + label
        taxonomy = next((_TAXONOMY[n] for n in failed if n in _TAXONOMY), "execution: error")
        return cls(sig, hashlib.sha256(sig.encode()).hexdigest()[:16], label[:200], taxonomy)


# The comments a labelling judge writes once `mask` has run (`domain/evaluation/decision.py`).
_LABEL_ONLY = re.compile(
    r".+ \(confidence <n>\)|P\(yes\)=<n> · pass when (?:yes|no) \(threshold <n>\)"
    r"|applies: .+ \(threshold <n>\)"
)


def is_bare_verdict(signature: str) -> bool:
    """True when the signature says only THAT a judge failed the run, never why: no exception,
    status or tool, and no written reason. Every wrong answer then shares one signature, whatever
    it was wrong about."""
    if features(signature)[0]:
        return False
    text = text_part(signature)
    reasons = text.partition(" :: ")[2] if text.startswith("[[") else text
    return all(_LABEL_ONLY.fullmatch(r) for r in reasons.split(" || "))


def features(signature: str):
    text = text_part(signature)
    prefix, sep, reason = text.partition(" :: ")
    if sep and prefix.startswith("[["):
        try:
            anchors, path = json.loads(prefix)
            if (
                isinstance(anchors, list)
                and isinstance(path, list)
                and all(isinstance(v, str) for v in anchors + path)
            ):
                return anchors, path, tokens(reason)
        except (TypeError, ValueError):
            pass
    return [], [], tokens(text)


def medoid(samples: dict[str, str]) -> str:
    """Exact cosine medoid of binary term vectors in linear time via the vector sum."""
    terms = {tid: tokens(mask(text)) for tid, text in samples.items()}
    total = Counter()
    for words in terms.values():
        for w in words:
            total[w] += 1 / sqrt(len(words))
    return min(
        terms, key=lambda t: (-sum(total[w] for w in sorted(terms[t])) / sqrt(len(terms[t]) or 1), t)
    )
