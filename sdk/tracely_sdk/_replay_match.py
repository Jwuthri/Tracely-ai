"""What changed between a recorded LLM call and the one replay is about to answer with it.

A recorded answer only speaks for the prompt and model it was recorded with, so a real change has
to be named, and the same call in another framing (a manual seam that passes only the prompt, a
provider's native blocks against the OpenAI shape the backend stores) must not be. Where one side
did not capture something, that is unknown, never a change. Pure: no spans, no fixture state."""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from typing import Any

Change = tuple[str, str]  # (kind: "prompt" | "input" | "model", what changed — never quotes content)

_SYSTEM_ROLES = ("system", "developer")
_REDACTIONS = re.compile(r"\[REDACTED\]|__REDACTED__")  # ours · OpenInference's

# ── volatile values ───────────────────────────────────────────────────────────
# System prompts routinely carry today's date, a clock, a request id. Those change on every run, so
# they are blanked on both sides before comparing.
# ponytail: a list of obvious shapes, not a diff of two recordings. The limit runs both ways: an
# edit that ONLY touches a date, time or id ("refunds before 2026-01-01" → "…2027-01-01", "open
# 9:00" → "open 8:00") is not reported, and any other per-run value (a counter, a user's name, live
# retrieved text) is. A bare weekday or number is real content and always compared.
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
)
_DAY = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b"
_NTH = r"\d{1,2}(?:st|nd|rd|th)?"
_VOLATILE = re.compile(
    rf"""
    \b[0-9a-f]{{8}}-(?:[0-9a-f]{{4}}-){{3}}[0-9a-f]{{12}}\b             # uuid
  | (?:\b{_DAY},?\s+)?(?:
        (?<!\d)\d{{4}}[-/]\d{{2}}[-/]\d{{2}}(?!\d)                      # 2027-01-01
      | (?<!\d)\d{{1,2}}/\d{{1,2}}/(?:\d{{4}}|\d{{2}})(?!\d)            # 1/1/2027
      | (?<!\d)\d{{1,2}}[.-]\d{{1,2}}[.-]\d{{4}}(?!\d)                  # 01.01.2027
      | \b{_MONTH}\s+{_NTH}\b(?:,?\s+\d{{4}}\b)?                        # January 1, 2027
      | \b{_NTH}\s+(?:of\s+)?{_MONTH}(?:,?\s+\d{{4}}\b)?                # 1 Jan 2027
      | \b{_MONTH}\s+\d{{4}}\b                                          # January 2027
    )
  | (?<!\d)\d{{1,2}}:\d{{2}}(?::\d{{2}}(?:[.,]\d+)?)?(?!\d)             # 9:05, 09:12:44.123
    (?:\s*[ap]\.?m\b\.?)?(?:\s*(?:Z|UTC|GMT|[+-]\d{{2}}:?\d{{2}})\b)?
  | (?<![\d.])1\d{{9}}(?:\d{{3}})?(?:\.\d+)?(?!\d)                      # unix seconds / millis
  | \b[a-z]{{2,12}}[_-](?=[a-z]*\d)[a-z0-9]{{12,}}\b                    # req_8fK2mQ9xLpZ4
  | \b(?=[a-f]*\d)[0-9a-f]{{16,}}\b                                     # trace id, digest
  | \b(?=[a-z]*\d)[a-z0-9]{{20,}}\b                                     # ulid, nanoid
    """,
    re.IGNORECASE | re.VERBOSE,
)
# "Today is Friday", "Current year: 2027": only volatile because of the words before them.
_VOLATILE_AFTER = re.compile(
    rf"\b((?:today(?:'s)?|(?:current |today's )?day(?: of (?:the )?week)?)(?: is|:)?\s+){_DAY}"
    r"|\b((?:current|this) year(?: is|:)?\s+)\d{4}\b",
    re.IGNORECASE,
)


def _normalize(text: str) -> str:
    text = _VOLATILE.sub("‹volatile›", text)
    text = _VOLATILE_AFTER.sub(lambda m: (m.group(1) or m.group(2)) + "‹volatile›", text)
    return " ".join(text.split())


def _same_text(recorded: str, live: str) -> bool:
    """Equal once volatile values are blanked. A redacted recording matches anything in its holes:
    the SDK scrubs PII as spans are exported, and the live call still has the real value."""
    first, *rest = _REDACTIONS.split(recorded)
    a, b = _normalize(first), _normalize(live)
    if not rest:
        return a == b
    parts = [a, *(_normalize(p) for p in rest)]
    if not b.startswith(parts[0]) or not b.endswith(parts[-1]):
        return False
    at = len(parts[0])
    for part in parts[1:-1]:
        found = b.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return at <= len(b) - len(parts[-1])


# ── reading an LLM input, whatever shape it is in ─────────────────────────────


@dataclass(frozen=True)
class LLMInput:
    full: bool  # a whole conversation; False = only the prompt was passed to a manual seam
    system: str | None  # None = not captured (unknown); "" = there is none
    user: tuple[str, ...]  # one text per content part
    last_user: str
    assistant: tuple[str, ...]
    tools: tuple[str, ...]


def _plain(v: Any) -> Any:
    """`v` as plain JSON. Provider messages are pydantic models live and the `SimpleNamespace`s
    replay rebuilt when they are a reply the agent appended."""

    def default(o: Any) -> Any:
        dump = getattr(o, "model_dump", None)
        if callable(dump):
            return dump(mode="json", exclude_none=True)
        return getattr(o, "__dict__", None) or str(o)

    try:
        return json.loads(json.dumps(v, default=default))
    except Exception:  # noqa: BLE001 — a shape json refuses (tuple keys, a cycle): not comparable
        return None


def _text(content: Any) -> str:
    """The prose in a message body. Reasoning, images and tool requests are not prose."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(t for t in map(_text, content) if t)
    if isinstance(content, dict):
        if content.get("type") in ("thinking", "reasoning"):
            return ""
        if isinstance(content.get("text"), str):
            return content["text"]
        return _text(content.get("content") or content.get("parts") or "")
    return ""


def _tool_result(part: Any) -> Any:
    """The result inside an Anthropic `tool_result` / Google `function_response` part, else None."""
    if not isinstance(part, dict):
        return None
    if part.get("type") == "tool_result":
        return part.get("content") or ""
    return (part.get("function_response") or part.get("functionResponse") or {}).get("response")


# What marks a dict as a (non-text) content part rather than a message that is itself data.
_PART_KEYS = {"type", "inline_data", "inlineData", "file_data", "fileData", "function_call", "functionCall"}


def _decoded(text: str) -> Any:
    """A message body that is itself JSON (or a Python repr) as its value: the backend stores it
    decoded, the live call still has the string."""
    if text.lstrip()[:1] in ("{", "["):
        for parse in (json.loads, ast.literal_eval):
            try:
                return parse(text.strip())
            except (ValueError, SyntaxError, MemoryError, RecursionError):
                pass
    return text


def _body_text(body: Any) -> str:
    """A message body as comparable text: its prose, or canonical JSON when it is data."""
    v = _decoded(body) if isinstance(body, str) else body
    text = _text(v)
    if not text and v and not (isinstance(v, list) and any(isinstance(p, dict) and _PART_KEYS & set(p) for p in v)):
        return json.dumps(v, sort_keys=True, default=str)
    data = _decoded(text)
    return text if isinstance(data, str) else json.dumps(data, sort_keys=True, default=str)


def read_llm_input(v: Any) -> LLMInput | None:
    """None when nothing comparable was captured (no input, or JSON cut short by a length limit)."""
    if isinstance(v, str):
        v = _decoded(v)
        if isinstance(v, str) and v.lstrip().startswith(('[{"', '{"')):
            return None
    if not isinstance(v, str):
        v = _plain(v)
    if isinstance(v, dict) and isinstance(v.get("messages"), list):  # a seam given the whole request
        v = [*([{"role": "system", "content": v["system"]}] if v.get("system") else []), *v["messages"]]
    if not v:
        return None
    full = isinstance(v, list) and any(isinstance(m, dict) and "role" in m for m in v)
    if full:
        messages = v
    elif isinstance(v, dict) and "role" in v:
        messages = [v]
    else:  # the prompt alone: a string, content parts, or the seam's own shape
        messages = [{"role": "user", "content": _body_text(v)}]

    said: dict[str, list[str]] = {"system": [], "user": [], "assistant": [], "tools": []}
    last_user = ""
    for m in messages:
        m = m if isinstance(m, dict) else {"content": m}
        role = str(m.get("role") or "user").lower()
        body = m.get("content") if m.get("content") is not None else m.get("parts")
        if role in _SYSTEM_ROLES:
            said["system"].append(_body_text(body))
        elif role in ("tool", "function") or m.get("tool_call_id"):
            said["tools"].append(_body_text(body))
        elif role in ("user", "human"):
            results = [_tool_result(p) for p in body] if isinstance(body, list) else []
            said["tools"] += [_body_text(r) for r in results if r is not None]
            if any(r is not None for r in results):
                body = [p for p, r in zip(body, results) if r is None]
            is_parts = isinstance(body, list) and any(isinstance(p, dict) for p in body)
            texts = [_body_text([p]) for p in body] if is_parts else [_body_text(body)]
            said["user"] += texts
            last_user = " ".join(t for t in texts if t.strip()) or last_user
        else:
            said["assistant"].append(_text(body))
    said = {k: [t for t in texts if t.strip()] for k, texts in said.items()}
    # No system message in a whole conversation means there was none, with one exception: native
    # Google `contents` (`parts`), which our drop-in recorded without the `system_instruction`.
    known = full and not any(isinstance(m, dict) and "parts" in m for m in messages)
    return LLMInput(
        full=full,
        system=" ".join(said["system"]) or ("" if known else None),
        user=tuple(said["user"]),
        last_user=last_user,
        assistant=tuple(said["assistant"]),
        tools=tuple(said["tools"]),
    )


def google_input(kwargs: dict) -> Any:
    """A `generate_content` request as role/content messages, with the system prompt Google carries
    in `config` folded in front. Without it a changed `system_instruction` is invisible."""
    contents, config = kwargs.get("contents"), kwargs.get("config")
    if contents is None:
        return None
    system = config.get("system_instruction") if isinstance(config, dict) else getattr(config, "system_instruction", None)
    messages: list[dict] = [{"role": "system", "content": _text(_plain(system))}] if system else []
    items = _plain(contents)
    for item in items if isinstance(items, list) else [items]:
        if isinstance(item, dict) and "parts" in item:
            messages.append({"role": item.get("role") or "user", "content": item["parts"]})
        else:
            messages.append({"role": "user", "content": item if isinstance(item, str) else [item]})
    return messages


# ── the comparison ────────────────────────────────────────────────────────────


def input_changes(recorded: LLMInput | None, live: LLMInput | None) -> list[Change]:
    if recorded is None or live is None:
        return []
    out: list[Change] = []
    if recorded.system is not None and live.system is not None and not _same_text(recorded.system, live.system):
        what = "added" if not recorded.system else "removed" if not live.system else "changed"
        out.append(("prompt", f"system prompt {what}"))
    # A case always replays its recorded user input, so a different user message is the code's
    # doing: an edited template, as much "the prompt" as the system message.
    both = recorded.full and live.full
    # The Google instrumentor records a tool result as plain user text: the live call knows better.
    asked = [t for t in recorded.user if t not in live.tools]
    if not _same_text(*((" ".join(asked), " ".join(live.user)) if both else (recorded.last_user, live.last_user))):
        out.append(("prompt", "user message changed"))
    if both:  # history: empty on one side means that framing did not carry it
        for what in ("assistant", "tools"):
            a, b = " ".join(getattr(recorded, what)), " ".join(getattr(live, what))
            if a and b and not _same_text(a, b):
                out.append(("input", "tool results changed" if what == "tools" else "earlier replies changed"))
    return out


def same_turn(recorded: LLMInput | None, live: LLMInput | None) -> bool:
    return bool(recorded and live and recorded.last_user) and _same_text(recorded.last_user, live.last_user)


# Bundles from before `request_model` only have the span's name. Manual and drop-in spans are named
# after the model, instrumentor spans are not ("ChatCompletion"), so a name counts as a model only
# when it reads like one. ponytail: known families; an unlisted one is "unknown" until re-recorded.
_MODEL_NAME = re.compile(
    r"(?:\w+\.)*(?:(?:chat)?gpt-|o\d(?:-|$)|claude-|gemini-|gemma-?\d|(?:meta-)?llama-?\d|(?:open-)?mi[sx]tral-|"
    r"ministral-|magistral-|codestral-|devstral-|command-[ar]|deepseek-|qwen|grok-|kimi-|glm-|nova-|phi-\d|sonar)",
    re.IGNORECASE,
)
_SNAPSHOT = re.compile(r"-(?:latest|\d{4}-\d{2}-\d{2}|\d{8}|\d{4}|\d{3})$")


def _same_model(a: str, b: str) -> bool:
    # A router prefix only one side has ("openai/gpt-4o", "models/gemini-…") is framing.
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def model_change(entry: dict, live: str) -> list[Change]:
    """`entry` is a recorded call: its span `name`, plus `request_model` / `response_model` when the
    bundle has them."""
    recorded = entry.get("request_model") or ""
    if not recorded and entry.get("response_model"):
        # Only the reply named a model, and a reply names the snapshot an alias resolved to.
        recorded = entry["response_model"]
        if _SNAPSHOT.search(recorded) and _same_model(_SNAPSHOT.sub("", recorded), re.sub("-latest$", "", live)):
            return []
    if not recorded:
        name = str(entry.get("name") or "").strip().rsplit(" ", 1)[-1]  # semconv: "chat gpt-4o"
        recorded = name if _MODEL_NAME.match(name.rsplit("/", 1)[-1]) else ""
    if not recorded or not live or _same_model(recorded, live):
        return []
    return [("model", f"model changed: {recorded} → {live}")]
