"""Prompt versions and playground grids: shapes, limits, diff and checks. No I/O.

Rendering lives in `tracely_sdk.prompts`, so the playground fills `{{variables}}` exactly as an
application does.
"""

from __future__ import annotations

import difflib
import json
from math import ceil
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from tracely_sdk.comparison import canonical
from tracely_sdk.prompts import render, variables

NAME = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"
LABEL = r"^[a-z0-9][a-z0-9_-]{0,39}$"
MAX_CONTENT_BYTES = 200_000
MAX_VARIANTS = 6
MAX_ROWS = 100
MAX_CELLS = 200
MAX_BUDGET_USD = 10.0
DEFAULT_OUTPUT_TOKENS = 1024


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Message(_Strict):
    role: Literal["system", "developer", "user", "assistant", "tool"]
    content: str | None = None
    name: str | None = Field(None, max_length=200)
    tool_call_id: str | None = Field(None, max_length=200)
    tool_calls: list[dict[str, Any]] | None = Field(None, max_length=100)

    @model_validator(mode="after")
    def _has_something(self):
        if self.content is None and not self.tool_calls:
            raise ValueError("A message needs content or tool calls")
        return self


class ModelSettings(_Strict):
    temperature: float | None = Field(None, ge=0, le=2, allow_inf_nan=False)
    top_p: float | None = Field(None, gt=0, le=1, allow_inf_nan=False)
    max_tokens: int | None = Field(None, ge=1, le=16_000)
    seed: int | None = None
    reasoning_effort: Literal["none", "minimal", "low", "medium", "high"] | None = None


class FunctionSpec(BaseModel):
    """Extra keys (`strict`) are kept and sent as they are."""

    model_config = ConfigDict(extra="allow")
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    parameters: dict[str, Any] | None = None


class Tool(_Strict):
    type: Literal["function"]
    function: FunctionSpec


class Content(_Strict):
    """What a version freezes, and what one playground column runs."""

    messages: list[Message] = Field(min_length=1, max_length=200)
    model: str = Field("", max_length=128)
    settings: ModelSettings = Field(default_factory=ModelSettings)
    tools: list[Tool] = Field(default_factory=list, max_length=128)

    @model_validator(mode="after")
    def _bounded(self):
        if len(canonical(self.body()).encode()) > MAX_CONTENT_BYTES:
            raise ValueError(f"A prompt is limited to {MAX_CONTENT_BYTES // 1000} KB")
        return self

    def body(self) -> dict[str, Any]:
        return {
            "messages": [m.model_dump(exclude_none=True) for m in self.messages],
            "model": self.model.strip(),
            "settings": self.settings.model_dump(exclude_none=True),
            "tools": [t.model_dump(exclude_none=True) for t in self.tools],
        }


class Variant(Content):
    """`prompt_name` and `prompt_version` say where the column came from. The server keeps them
    only while the messages and tools are still that version's."""

    prompt_name: str | None = Field(None, pattern=NAME)
    prompt_version: int | None = Field(None, ge=1)


class DatasetRows(_Strict):
    name: str = Field(min_length=1, max_length=200)
    version: int | None = Field(None, ge=1)
    limit: int = Field(20, ge=1, le=MAX_ROWS)


class Grid(_Strict):
    variants: list[Variant] = Field(min_length=1, max_length=MAX_VARIANTS)
    rows: list[dict[str, Any]] | None = Field(None, min_length=1, max_length=MAX_ROWS)
    dataset: DatasetRows | None = None
    check: Literal["none", "exact", "contains"] = "none"
    budget_usd: Annotated[float, Field(gt=0, le=MAX_BUDGET_USD, allow_inf_nan=False)] = 1.0

    @model_validator(mode="after")
    def _one_source(self):
        if (self.rows is None) == (self.dataset is None):
            raise ValueError("Pass typed rows or a dataset, not both")
        return self


def row_values(row: dict[str, Any]) -> dict[str, Any]:
    """A dataset row as prompt variables: `{{input}}` is the whole input, and each field of a
    structured input is a variable too. The expected answer is never one: a prompt that could
    read it would score itself."""
    value = row["input"]
    return {"input": value, **value} if isinstance(value, dict) else {"input": value}


def rendered(variants: list[dict], rows: list[dict]) -> list[list[dict]]:
    """Every cell's messages, row by row. Raises ValueError for a row that lacks a variable, and
    for a column that ignores several different inputs (it would be paid for the same call)."""
    for i, v in enumerate(variants, 1):
        if len(rows) > 1 and not variables(v["messages"]):
            raise ValueError(f"Column {i} uses no variables, so every input would give the same call. Add {{{{input}}}}.")
    cells = []
    for n, row in enumerate(rows, 1):
        for i, v in enumerate(variants, 1):
            try:
                cells.append(render(v["messages"], row_values(row)))
            except ValueError as exc:
                raise ValueError(f"Input {n}, column {i}. {exc}") from None
    return cells


def quote_tokens(messages: list[dict], tools: list[dict]) -> int:
    """Input tokens before the call, at four bytes a token (the evaluator playground's rule)."""
    return ceil(len(json.dumps([messages, tools], ensure_ascii=False).encode()) / 4)


def grade(check: str, output: str, expected: Any) -> bool | None:
    """Case and spacing are ignored. None when there is nothing to compare."""
    if check == "none" or expected in (None, ""):
        return None
    want = " ".join((expected if isinstance(expected, str) else canonical(expected)).casefold().split())
    got = " ".join(output.casefold().split())
    return got == want if check == "exact" else want in got


def as_text(content: dict[str, Any]) -> str:
    """A version as readable lines, for the diff."""
    head = [f"model: {content['model'] or 'not set'}"]
    head += [f"{k}: {v}" for k, v in sorted(content["settings"].items())]
    parts = ["\n".join(head)]
    for m in content["messages"]:
        extra = {k: v for k, v in m.items() if k not in ("role", "content")}
        parts.append("\n".join(
            [f"[{m['role']}]", *([m["content"]] if m.get("content") else []),
             *([json.dumps(extra, indent=2, ensure_ascii=False)] if extra else [])]
        ))
    parts += [f"[tool {t['function']['name']}]\n" + json.dumps(t["function"], indent=2, ensure_ascii=False)
              for t in content["tools"]]
    return "\n\n".join(parts)


def diff(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, str]]:
    """Whole-text line diff: `{kind: same | added | removed, text}`."""
    a, b = as_text(before).split("\n"), as_text(after).split("\n")
    lines: list[dict[str, str]] = []
    for op, i, i2, j, j2 in difflib.SequenceMatcher(None, a, b, autojunk=True).get_opcodes():
        if op == "equal":
            lines += [{"kind": "same", "text": t} for t in a[i:i2]]
        else:
            lines += [{"kind": "removed", "text": t} for t in a[i:i2]]
            lines += [{"kind": "added", "text": t} for t in b[j:j2]]
    return lines
