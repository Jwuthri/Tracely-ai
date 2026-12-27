"""Jev calls that share an item within a single dependency wave.

Only the call is deferred. The judge still selects the spans, resolves each template,
applies run_if and checks its own context first. A pending result is private to dispatch
and always ungraded until replaced. No process-wide queue or cross-project answer cache.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

import structlog

from tracely.domain import introspection
from tracely.domain.evaluation import budget, decision
from tracely.domain.evaluation.results import EvalResult
from tracely.infrastructure.llm import provider

if TYPE_CHECKING:
    from tracely.domain.evaluation.evaluators.llm_judge import LLMJudgeEvaluator

log = structlog.get_logger()
# A runtime capability, impossible to turn on via saved JSON.
DEFER = object()
_MAX_REQUEST_TOKENS = 64_000


class PendingDecision(EvalResult):
    """The normal step loop stamps span id and coverage on this result before grouping."""

    def __init__(
        self,
        judge: LLMJudgeEvaluator,
        config: dict,
        model: str,
        state: str,
        questions: dict,
        retry: Callable[[], EvalResult],
    ):
        super().__init__(judge.score_name, judge.level, "ERROR", graded=False, error=True)
        self.judge = judge
        self.config = config
        self.model = model
        self.state = state
        self.questions = questions
        self.retry = retry
        self.result: EvalResult | None = None
        self.projection: dict | None = None
        rec = introspection.active()
        self.target = rec.target if rec else ""
        if rec:
            rec.target = ""

    def finish(self, result: EvalResult) -> None:
        result.name = self.name
        result.target_span_id = self.target_span_id
        result.comment += self.comment  # coverage suffix for capped step columns
        self.result = result

    def individual(self) -> EvalResult:
        if rec := introspection.active():
            rec.label = self.name
            rec.target = self.target
        return self.retry()


def _chunks(items: list[PendingDecision]) -> Iterator[list[PendingDecision]]:
    """The per-question budget was checked by the judge. Also cap the combined request."""
    state = budget.estimate_tokens(items[0].state)
    used, chunk = state, []
    for i, item in enumerate(items):
        namespaced = {f"c{i}_{qid}": q for qid, q in item.questions.items()}
        size = budget.estimate_tokens(json.dumps(namespaced, ensure_ascii=False))
        if chunk and used + size > _MAX_REQUEST_TOKENS:
            yield chunk
            used, chunk = state, []
        used += size
        chunk.append(item)
    if chunk:
        yield chunk


def _split(total: int, weights: list[int]) -> list[int]:
    """Integer apportionment by cumulative weight. Every token is counted exactly once."""
    scale = sum(weights)
    parts = []
    running = allocated = 0
    for weight in weights:
        running += weight
        boundary = total * running // scale
        parts.append(boundary - allocated)
        allocated = boundary
    return parts


def _allocations(items: list[PendingDecision], usage: dict) -> list[dict]:
    if not usage:
        return [{} for _ in items]
    # Weight by equal shares of the state plus each column's own question bytes.
    # The actual provider cost remains on the recorded call, never on each result.
    state = len(items[0].state.encode())
    weights = [
        state + len(items) * len(json.dumps(i.questions, ensure_ascii=False).encode())
        for i in items
    ]
    inputs = _split(usage["input_tokens"], weights)
    outputs = _split(usage["output_tokens"], [len(i.questions) for i in items])
    return [
        dict(
            input_tokens=a,
            output_tokens=b,
            total_tokens=a + b,
            model=items[0].model,
            allocation="estimated",
            batch_columns=len(items),
        )
        for a, b in zip(inputs, outputs)
    ]


def _grade(
    item: PendingDecision,
    first: PendingDecision,
    subset: dict,
    share: dict,
) -> EvalResult:
    if any(answer is None for answer in subset.values()):
        result = item.individual()
        # A partial response may itself be billable. Include its token share as
        # well as the retry, without repricing another model's fallback as Jev.
        extra = result.usage or {}
        if (
            share
            and (not extra or extra["model"] == item.model)
            and share["total_tokens"] + extra.get("total_tokens", 0) < 1 << 63
        ):
            for key in ("input_tokens", "output_tokens", "total_tokens"):
                share[key] += extra.get(key, 0)
            result.usage = share
    else:
        result = item.judge._decision_result(decision.answer_fields(item.config, subset))
        result.usage = share or None
        if introspection.active() and item is not first:
            # The shared generation lives under the first column. Keep a bounded
            # prompt preview under each sibling so re-running the first alone
            # cannot erase the evidence behind another cell.
            item.projection = {
                "name": item.target or f"Shared Jev call with {first.name}",
                "model": item.model,
                "input": json.dumps(
                    {"state": first.state, "questions": item.questions}, ensure_ascii=False
                )[:20_001],
                "output": json.dumps(subset, ensure_ascii=False)[:20_001],
            }
    return result


def _batch(items: list[PendingDecision]) -> None:
    first = items[0]
    if len(items) == 1:
        first.finish(first.individual())
        return
    started = time.monotonic()
    questions = {
        f"c{index}_{qid}": question
        for index, item in enumerate(items)
        for qid, question in item.questions.items()
    }
    if rec := introspection.active():
        # Column names are private to the recording. Send only positional ids to Jev.
        rec.label = first.name
        names = ", ".join(item.name for item in items)
        rec.target = " · ".join(filter(None, [first.target, f"Jev: {names}"]))
    usage: dict = {}
    retries = 0
    completed = 0
    try:
        try:
            answers = provider.run_decision(
                first.state,
                questions,
                model=first.model,
                on_usage=usage.update,
            )
        except provider.DecisionIncompleteError as exc:
            # Complete columns are independent even when a sibling question is missing.
            answers, usage = exc.answers, exc.usage
        except (
            provider.ContextOverflowError,
            provider.DecisionRequestRejected,
            json.JSONDecodeError,
        ):
            # Individual requests can still fit. Each gets its ordinary fallback/skip policy.
            answers = {}
        except Exception as exc:
            # A provider outage, rejected key or exhausted 429 retries must not amplify
            # into N more requests.
            for item in items:
                item.finish(item.judge._error(item.model, exc))
            return

        for n, (item, share) in enumerate(zip(items, _allocations(items, usage))):
            subset = {q: answers.get(f"c{n}_{q}") for q in item.questions}
            retries += int(any(answer is None for answer in subset.values()))
            try:
                result = _grade(item, first, subset, share)
            except Exception as exc:
                # A bad legacy threshold or malformed saved criteria must not discard
                # the other columns' answers or the provider receipt.
                result = item.judge._error(item.model, exc)
                result.usage = share or None
            item.finish(result)
            completed += int(result.graded)
    finally:
        elapsed = max(time.monotonic() - started, 1e-9)
        saved = len(items) - 1 - retries if completed or retries else 0
        log.info(
            "jev_batch",
            model=first.model,
            columns=len(items),
            graded=completed,
            questions=len(questions),
            individual_retries=retries,
            requests_saved=saved,
            state_bytes_saved=saved * len(first.state.encode()),
            elapsed_ms=round(elapsed * 1000, 2),
            grades_per_second=round(completed / elapsed, 2),
            batch_input_tokens=usage.get("input_tokens"),
            batch_cost_usd=usage.get("cost_usd"),
        )


def resolve(columns: list[list[EvalResult]]) -> dict[str, list[dict]]:
    """Resolve pending calls, preserving each column's original result order."""
    groups = defaultdict(list)
    for results in columns:
        for item in results:
            if isinstance(item, PendingDecision):
                groups[item.level, item.target_span_id, item.model, item.state].append(item)
    for group in groups.values():
        for chunk in _chunks(group):
            try:
                _batch(chunk)
            except Exception as exc:
                # Isolate unexpected local conversion errors to the incomplete results.
                log.warning("jev_batch_failed", error=type(exc).__name__)
                for item in chunk:
                    if item.result is None:
                        item.finish(item.judge._error(item.model, exc))
    previews = defaultdict(list)
    for results in columns:
        for i, item in enumerate(results):
            if isinstance(item, PendingDecision):
                assert item.result is not None
                results[i] = item.result
                if item.projection:
                    previews[item.name].append(item.projection)
    return previews
