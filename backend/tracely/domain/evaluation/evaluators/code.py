"""Code evaluators: a customer's own Python function as a column.

Nothing in this module runs that function. It decides what the function is given (`code_items`)
and reads what came back as untrusted input (`code_result`); the run itself happens in a sandbox
(`services/code_eval_service.py`), and the service hands the finished results to
`CodeEvaluator.run` through the config, so they are written by the same path as every other grade.

The contract is `def evaluate(item)` returning `True`/`False`, a number, or
`{"pass": bool, "score": number, "reason": str}` with at least one of the first two. Anything else
is an ERROR: never a pass, and never a failure blamed on the agent.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from typing import Any, ClassVar

from tracely.domain.evaluation.evaluators.base import (
    CONVERSATION,
    RUN,
    SPAN,
    STEP_LEVELS,
    Evaluator,
    default_registry,
)
from tracely.domain.evaluation.results import EvalResult, RunContext
from tracely.domain.evaluation.text import agent_answer, user_message
from tracely.domain.evaluation.verdict import ERROR
from tracely.domain.introspection import json_value
from tracely.domain.traces.spans import root_span

KIND = "code"
CODE_LEVELS = (CONVERSATION, RUN, *STEP_LEVELS)
SPAN_TYPES = (  # every type otel/types.py can give a span
    "TOOL", "GENERATION", "CHAIN", "THINKING", "AGENT", "RETRIEVER", "EMBEDDING", "GUARDRAIL",
    "DELEGATE", "SKILL", "SPAN",
)
MAX_CODE_CHARS = 50_000
MAX_REASON_CHARS = 500
CFG_CODE_RESULTS = "__code_results__"  # the sandbox's finished results, injected per run
_CONFIG_KEYS = {"code", "threshold", "advisory", "span_types", "execution_mode"}
_DEFINES_EVALUATE = re.compile(r"^def\s+evaluate\s*\(", re.M)


def check_config(level: str, config: dict) -> None:
    """Raise ValueError when a code evaluator cannot work as saved. The code is NOT compiled here:
    even parsing a stranger's source is work this process should not do."""
    if level not in CODE_LEVELS:
        raise ValueError(f"level must be one of {', '.join(CODE_LEVELS)}")
    if unknown := sorted(set(config) - _CONFIG_KEYS):
        raise ValueError(f"a code evaluator does not take {', '.join(unknown)}")
    code = config.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("config.code is required: a Python function named evaluate")
    if len(code) > MAX_CODE_CHARS:
        raise ValueError(f"config.code is over {MAX_CODE_CHARS} characters")
    if not _DEFINES_EVALUATE.search(code):
        raise ValueError("config.code must define `def evaluate(item):` at the top level")
    threshold = config.get("threshold")
    if threshold is not None and (
        isinstance(threshold, bool) or not isinstance(threshold, int | float) or not math.isfinite(threshold)
    ):
        raise ValueError("config.threshold must be a number")
    if config.get("execution_mode") not in (None, "batch"):
        raise ValueError("a code evaluator grades each item on its own: execution_mode must be batch")
    types = config.get("span_types")
    # A type no span has would leave a column that never grades anything, without saying so.
    if types is not None and not (isinstance(types, list) and types and all(t in SPAN_TYPES for t in types)):
        raise ValueError(f"config.span_types must be a list drawn from {', '.join(SPAN_TYPES)}")


# ── what the function receives ───────────────────────────────────────────────


def _ms(span: dict) -> float | None:
    start, end = span.get("start_time"), span.get("end_time")
    if isinstance(start, datetime) and isinstance(end, datetime):
        return round((end - start).total_seconds() * 1000, 3)
    return None


def _data(value: Any) -> Any:
    return json_value(value) if isinstance(value, str) else value


def _span(span: dict) -> dict:
    return {
        "id": span.get("span_id") or "",
        "parent_id": span.get("parent_span_id") or "",
        "trace_id": span.get("trace_id") or "",
        "type": span.get("type") or "",
        "name": span.get("name") or "",
        "is_error": span.get("level") == "ERROR",
        "error": span.get("status_message") or "",
        "start_time": span.get("start_time"),
        "duration_ms": _ms(span),
        "model": span.get("model_id") or "",
        "tokens": span.get("tokens") or 0,
        "cost": span.get("cost") or 0,
        "input": _data(span.get("input")),
        "output": _data(span.get("output")),
        "metadata": span.get("metadata") or {},
    }


def _message(spans: list[dict], root: dict) -> dict:
    return {
        "trace_id": root.get("trace_id") or "",
        "env": root.get("env") or "",
        "input": user_message(root),
        "output": agent_answer(root),
        "duration_ms": _ms(root),
        "spans": [_span(s) for s in spans],
    }


def code_items(ctx: RunContext, level: str, config: dict) -> list[tuple[str, dict]]:
    """`[(span_id, item)]` for one evaluator on one trace or thread; `span_id` is "" above step
    level. Plain data only. The steps are the ones a judge at this level would grade."""
    if level == CONVERSATION:
        by_trace: dict[str, list[dict]] = {}
        for s in ctx.spans:
            by_trace.setdefault(s.get("trace_id") or "", []).append(s)
        turns = [_message(spans, root_span(spans)) for spans in by_trace.values()]
        return [("", {"thread_id": ctx.thread_id, "turns": turns})]
    if level == RUN:
        return [("", {"thread_id": ctx.thread_id, **_message(ctx.spans, ctx.root)})]
    wanted = {str(t).upper() for t in config.get("span_types") or []} if level == SPAN else {level}
    root_id = (ctx.root or {}).get("span_id", "")
    return [
        (s["span_id"], {"thread_id": ctx.thread_id, **_span(s)})
        for s in ctx.spans
        if (not wanted or s.get("type") in wanted)
        and s.get("span_id") != root_id
        and (s.get("input") or s.get("output"))
    ]


def item_json(item: dict) -> bytes:
    return json.dumps(
        item, ensure_ascii=False,
        default=lambda v: v.isoformat() if isinstance(v, datetime) else str(v),
    ).encode("utf-8", "replace")


# ── what came back ───────────────────────────────────────────────────────────


def _number(value: Any) -> float | None:
    """A finite number, or None. `True` is not 1 here, and an int too big for a float is not one."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _clean(text: str) -> str:
    """Storable text: a NUL byte or a lone surrogate from a check would fail the whole write."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode()[:MAX_REASON_CHARS]


def code_error(level: str, why: str, span_id: str = "") -> EvalResult:
    """Recorded like a judge whose model call failed (`LLMJudgeEvaluator._error`): the roll-ups
    drop it, the gate counts the conversation as not graded, and no writer lets it replace an
    earlier PASS or FAIL."""
    return EvalResult(
        "", level, ERROR, data_type="TEXT", string_value="Error", target_span_id=span_id,
        comment=_clean(f"Not graded: {why}"), graded=False, error=True,
    )


def code_result(level: str, config: dict, span_id: str, outcome: Any) -> EvalResult:
    """One line of the sandbox's output as a result. `outcome` is UNTRUSTED: it is
    `{"r": json text}` or `{"e": message}` when the runner wrote it, and anything at all when the
    check found a way to write it instead."""
    if not isinstance(outcome, dict):
        return code_error(level, "the check produced no result", span_id)
    if isinstance(outcome.get("e"), str):
        return code_error(level, outcome["e"], span_id)
    try:
        value = json.loads(outcome.get("r"))
    except (TypeError, ValueError, RecursionError):
        return code_error(level, "the check's result could not be read", span_id)

    passed: bool | None = None
    score: float | None = None
    reason: Any = ""
    if isinstance(value, bool):
        passed = value
    elif isinstance(value, dict):
        reason = value.get("reason")
        if value.get("pass") is not None:
            if not isinstance(value["pass"], bool):
                return code_error(level, '"pass" must be True or False', span_id)
            passed = value["pass"]
        if value.get("score") is not None:
            score = _number(value["score"])
            if score is None:
                return code_error(level, '"score" must be a finite number', span_id)
        if reason is not None and not isinstance(reason, str):
            return code_error(level, '"reason" must be text', span_id)
        if passed is None and score is None:
            return code_error(level, 'evaluate returned a dict without "pass" or "score"', span_id)
    elif value is None:
        return code_error(level, "evaluate returned None. Return True, False, a number or a dict", span_id)
    else:
        score = _number(value)
        if score is None:
            kind = "a number that is not finite" if isinstance(value, int | float) else type(value).__name__
            return code_error(level, f"evaluate returned {kind}, not True, False, a number or a dict", span_id)

    if passed is None and config.get("threshold") is not None:
        passed = score >= float(config["threshold"])
    return EvalResult(
        "", level,
        "" if passed is None else "PASS" if passed else "FAIL",
        data_type="BOOLEAN" if score is None else "NUMERIC",
        value=score if score is not None else float(bool(passed)),
        target_span_id=span_id,
        comment=_clean(reason or ""),
    )


@default_registry.register
class CodeEvaluator(Evaluator):
    """Hands over what the sandbox already produced. It never executes the code: with no results
    injected it reports an error, so a caller that skipped the sandbox is visible, not a pass."""

    kind: ClassVar[str] = KIND

    def run(self, ctx: RunContext, params: dict) -> list[EvalResult]:
        results = params.get(CFG_CODE_RESULTS)
        if results is None:
            return [code_error(self.level, "the check was not sent to a sandbox")]
        return results
