"""Preview a draft or compare two saved versions without writing to the evaluation pipeline."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from math import ceil, isfinite

from tracely.domain.evaluation import decision
from tracely.domain.evaluation.evaluators import (
    CONVERSATION, LLMJudgeEvaluator, default_registry,
)
from tracely.domain.evaluation.evaluators.base import CFG_DEPENDENCIES
from tracely.domain.evaluation.results import EvalResult, RunContext, chain_payload
from tracely.domain.evaluation.template_resolver import references_conversation_scope
from tracely.domain.evaluation.text import user_message
from tracely.domain.traces.spans import root_span
from tracely.infrastructure.llm import provider
from tracely.infrastructure.spans import TraceReader


class QuoteJudge(LLMJudgeEvaluator):
    """Use the same prompt renderer, conditions and context checks as a real run.
    Replace both provider operations with local token estimates.
    """

    def _quote(self, model: str, prompt: str, output: int) -> EvalResult:
        return EvalResult("", self.level, "", graded=False, usage={
            "model": model, "input_tokens": ceil(len(prompt.encode()) / 4),
            "output_tokens": output,
        })

    def _decision_call(self, config, state, questions, *, model):
        return self._quote(model, decision.request_text(state, questions), 0)

    def _llm_call(self, config, output_type, *, system_prompt, body, model, chat_id):
        if decision.is_decision_output(output_type):
            system_prompt = decision.fallback_system_prompt(config)
        schema = config.get("output_schema")
        return self._quote(
            model or provider.default_model_id(),
            system_prompt + body + (json.dumps(schema) if schema else ""),
            256,
        )


def _context(project_id, level, configs, item):
    reader = TraceReader()
    thread = item["thread"]
    if level == CONVERSATION:
        spans = reader.read_thread_spans(project_id, thread)
        trace = ""
    else:
        trace = item["trace_id"]
        spans = reader.read_spans(project_id, trace)
    if not spans or any(s.get("internal_kind") for s in spans):
        return None
    history = None
    if trace and thread != trace and any(
        references_conversation_scope(c.get("template_variables") or []) for c in configs
    ):
        history = reader.read_thread_spans(project_id, thread)
        if any(s.get("internal_kind") for s in history):
            return None
    root = root_span(spans)
    return RunContext(project_id, trace, root.get("agent_run_id") or trace, spans, root,
                      thread_id=thread, thread_spans=history)


def _config(config, scores):
    # Only recorded prerequisite results. Previewing one column must never spend on another.
    deps = defaultdict(list)
    for score in scores:
        if score["name"] not in (config.get("depends_on") or []):
            continue
        if score["verdict"] in {"ERROR", "SKIP", "NOT_RUN"}:
            continue
        deps[score["name"]].append({
            "span_id": score.get("observation_id") or "",
            "payload": chain_payload(
                value=score.get("value"), verdict=score["verdict"],
                comment=score.get("comment") or "", string_value=score.get("string_value") or "",
            ),
        })
    return {**config, CFG_DEPENDENCIES: dict(deps), "max_spans": 1}


def _cell(verdict, value, output, comment):
    return {
        "verdict": verdict or "INFO",
        "value": value if value is not None and isfinite(value) else None,
        "output": (output or "")[:280], "comment": (comment or "")[:400],
    }


def _draft(result):
    if result is None:
        return _cell("NOT_RUN", None, "", "No matching item or prompt variables.")
    if result.error or result.verdict == "ERROR":
        return _cell("ERROR", None, "", "Couldn’t grade this item. Check the model and workspace key.")
    return _cell(result.verdict, result.value, result.string_value, result.comment)


def compare(project_id, kind, level, configs, name, items, scores, labels, confirmed, evaluator_id, versions):
    """The sample and its cost must still match what the reviewer saw before any provider call."""
    contexts = []
    usages = []
    rows = []
    with provider.use_project_key(project_id):
        if kind == "llm_judge" and not provider.llm_enabled():
            raise ValueError("Add a workspace OpenRouter key in Settings to try an AI judge.")
        for item in items:
            ctx = _context(project_id, level, configs, item)
            if not ctx:
                continue
            history = scores.get(ctx.trace_id or ctx.thread_id, [])
            prepared = [_config(c, history) for c in configs]
            span = ""
            if kind == "llm_judge":
                targets = set()
                for cfg in prepared:
                    estimator = QuoteJudge()
                    estimator.level = level
                    estimator.score_name = name
                    preview = estimator.run(ctx, cfg)
                    targets.add((preview[0].target_span_id or "") if preview else "")
                    if preview and preview[0].usage:
                        usages.append(preview[0].usage)
                if len(targets) > 1:
                    raise ValueError("These versions select different steps. Choose a compatible pair.")
                span = targets.pop()
            elif level == "TOOL":
                span = next((s["span_id"] for s in ctx.spans if s["type"] == "TOOL"), "")
            before = next((s for s in history if name and s["name"] == name
                           and s["evaluation_level"] == level
                           and (s.get("observation_id") or "") == span), None)
            rows.append({
                "trace_id": item["trace_id"], "thread_id": ctx.thread_id, "span_id": span,
                "preview": user_message(ctx.root)[:120],
                "before": _cell(before["verdict"], before.get("value"), before.get("string_value"),
                                before.get("comment")) if before and not versions else None,
                "human": labels.get((ctx.trace_id, ctx.thread_id, span)),
            })
            contexts.append((ctx, prepared))
        if any(u["input_tokens"] > 32000 for u in usages):
            raise ValueError("A sample exceeds the 32k input token preview limit. Narrow the prompt.")
        cost = None
        if all(provider.has_known_price(u["model"]) for u in usages):
            cost = sum(
                provider.estimate_cost_usd(u["model"], u["input_tokens"], u["output_tokens"])
                for u in usages
            )
        if versions and cost is None:
            raise ValueError("Pricing is unavailable for this pair. Choose versions with known model prices.")
        if cost is not None and cost > 1:
            raise ValueError("This preview would exceed $1 estimated spend. Try fewer items or another model.")
        # Concurrency check, not a credential. Bind to workspace, draft, sample, inputs and prices.
        key = [project_id, kind, level, evaluator_id, versions, name, configs, rows, usages, cost,
               [(c.spans, c.thread_spans, cfg) for c, cfg in contexts]]
        digest = hashlib.sha256(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()
        if confirmed:
            if confirmed != digest or not rows:
                return None
            slots = ("before", "after") if versions else ("after",)
            for row, (ctx, prepared) in zip(rows, contexts):
                for slot, cfg in zip(slots, prepared, strict=True):
                    try:
                        results = default_registry.dispatch(kind, cfg, name, level, ctx)
                        row[slot] = _draft(results[0] if results else None)
                    except Exception:
                        row[slot] = _cell("ERROR", None, "", "Couldn’t evaluate this item.")
        return {
            "sample": digest, "rows": rows, "estimated_usd": cost, "grades": len(usages),
            "models": sorted({u["model"] for u in usages}),
        }
