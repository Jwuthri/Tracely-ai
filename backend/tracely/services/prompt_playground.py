"""Run a grid of prompt variants by inputs: quote it, advance it in slices, save it as experiments.

The calls leave no trace: nothing here opens an introspection recording or writes a span, so a
playground cell can be neither listed, counted nor evaluated as production traffic.
"""

from __future__ import annotations

import contextvars
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import structlog
from tracely_sdk.comparison import fingerprint

from tracely.config import settings
from tracely.domain import prompts
from tracely.infrastructure.db import prompt_queries
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import PlaygroundCell, PlaygroundRun, PythonResult, PythonRun
from tracely.infrastructure.llm import provider

log = structlog.get_logger()

PARALLEL = 4
CALL_TIMEOUT_S = 90
# Longer than one batch can take: a call's timeout, plus `run_chat`'s minute of retries, plus the
# last attempt. Renewed before each batch.
LEASE_S = 420
STALE_S = 180  # a run untouched for this long has lost its chain: reading it starts a new one
NO_KEY = "The playground needs this workspace's OpenRouter key. Add one in Settings → API keys."


def _cap(variant: dict) -> int:
    return provider.output_cap(variant["model"], variant["settings"].get("max_tokens") or prompts.DEFAULT_OUTPUT_TOKENS)


def _quote(variant: dict, messages: list[dict]) -> float:
    """The cell's cost if the model writes all it is allowed to."""
    return provider.estimate_cost_usd(
        variant["model"], prompts.quote_tokens(messages, variant["tools"]), _cap(variant)
    )


def estimate(project_id: str, variants: list[dict], rows: list[dict], budget_usd: float) -> dict[str, Any]:
    """What the grid would cost and what stops it from running. ValueError when it can't be built."""
    cells = prompts.rendered(variants, rows)
    with provider.use_project_key(project_id):
        key = provider.llm_enabled()
    models = list(dict.fromkeys(v["model"] for v in variants))
    unusable = [m for m in models if not m or provider.is_decision_model(m)]
    unpriced = [m for m in models if m not in unusable and not provider.has_known_price(m)]
    usd = None if unusable or unpriced else sum(
        _quote(variants[i % len(variants)], messages) for i, messages in enumerate(cells)
    )
    problem = ""
    if len(cells) > prompts.MAX_CELLS:
        problem = f"{len(cells)} calls is over the limit of {prompts.MAX_CELLS}. Use fewer inputs or columns."
    elif unusable:
        problem = "Choose a model that writes text for every column."
    elif unpriced:
        problem = f"No known price for {', '.join(unpriced)}, so a budget can't limit it. Choose another model."
    elif usd is not None and usd > budget_usd:
        problem = f"This could cost up to ${usd:.2f}, over the ${budget_usd:.2f} budget."
    elif not key:
        problem = NO_KEY
    return {"cells": len(cells), "estimated_usd": usd, "unpriced": unpriced, "key_configured": key, "problem": problem}


def call(variant: dict, messages: list[dict]) -> dict[str, Any]:
    """One cell. Tools are offered to the model and its calls are returned; nothing runs them."""
    conf = variant["settings"]
    started = time.monotonic()
    try:
        reply = provider.run_chat(
            messages,
            model=variant["model"],
            tools=variant["tools"] or None,
            # `run_chat` defaults to 0, which is not what an application that sets nothing gets.
            temperature=conf.get("temperature", 1.0),
            top_p=conf.get("top_p"),
            seed=conf.get("seed"),
            reasoning_effort=conf.get("reasoning_effort"),
            max_output_tokens=_cap(variant),
            timeout_s=CALL_TIMEOUT_S,
            cache_prompt=False,
        )
    except Exception as exc:  # the cell shows the provider's own message; the others go on
        return {"error": str(exc)[:1000], "output": "", "tool_calls": []}
    usage = reply["usage"]
    tokens_in, tokens_out = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
    return {
        "output": reply["content"][:100_000],
        "tool_calls": reply["tool_calls"] + reply["invalid_tool_calls"],
        "finish_reason": reply["finish_reason"],
        "latency_ms": round((time.monotonic() - started - float(usage.get("waited_s") or 0)) * 1000),
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        # The larger of the two: OpenRouter reports 0 for a call billed to the customer's own
        # upstream key (see `audit_service._call_cost`).
        "cost_usd": max(float(usage.get("cost_usd") or 0), provider.estimate_cost_usd(variant["model"], tokens_in, tokens_out)),
    }


def tick(run_id: str, *, slice_s: float | None = None) -> dict[str, Any]:
    """Advance one grid for a slice. `more` says whether to queue another tick.

    Each batch is committed before the next starts, so a killed worker repeats at most
    `PARALLEL` calls. ponytail: the spend of those lost calls is not counted."""
    deadline = time.monotonic() + (settings.audit_slice_s if slice_s is None else slice_s)
    token = str(uuid4())
    with SyncSessionLocal() as s:
        if not prompt_queries.lease_claim(s, run_id, token, now=time.time(), lease_s=LEASE_S):
            return {"more": False}
        s.commit()
        run = s.get(PlaygroundRun, run_id)
        project_id, total, budget, config = run.project_id, run.total, run.budget_usd, run.config
        variants, rows = config["variants"], config["rows"]
        pending = sorted(set(range(total)) - prompt_queries.positions_done(s, run_id))
        cells = prompts.rendered(variants, rows)
        s.commit()  # no transaction stays open across the model calls

        def finish(status: str, error: str = "") -> dict[str, Any]:
            # A cancel that landed meanwhile wins: only a run still RUNNING gets a new status.
            s.refresh(run)
            if run.status == "RUNNING":
                prompt_queries.lease_update(s, run_id, token, status=status, error=error[:500])
            prompt_queries.lease_update(s, run_id, token, lease="", lease_until=0.0)
            s.commit()
            return {"more": False}

        with provider.use_project_key(project_id), ThreadPoolExecutor(PARALLEL) as pool:
            while pending:
                s.refresh(run)
                if run.status != "RUNNING":
                    return finish(run.status)
                if not provider.llm_enabled():
                    return finish("ERROR", NO_KEY)
                batch, room = [], budget - run.spend_usd
                for position in pending[:PARALLEL]:
                    room -= _quote(variants[position % len(variants)], cells[position])
                    if room < 0:
                        break
                    batch.append(position)
                if not batch:
                    return finish("BUDGET", "Stopped before the next call, which could have passed the budget.")
                spend = run.spend_usd
                if not prompt_queries.lease_update(
                    s, run_id, token, lease_until=time.time() + LEASE_S, touched_at=time.time()
                ):
                    s.rollback()
                    return {"more": False}
                s.commit()
                futures = [
                    # The project key is a context variable, so each thread needs its own copy.
                    pool.submit(contextvars.copy_context().run, call, variants[p % len(variants)], cells[p])
                    for p in batch
                ]
                results = [f.result() for f in futures]
                for position, result in zip(batch, results, strict=True):
                    row = rows[position // len(variants)]
                    passed = None if result.get("error") else prompts.grade(
                        config["check"], result["output"], row.get("expected")
                    )
                    s.add(PlaygroundCell(run_id=run_id, position=position, result={**result, "passed": passed}))
                spend += sum(r.get("cost_usd") or 0.0 for r in results)
                if not prompt_queries.lease_update(s, run_id, token, spend_usd=spend, touched_at=time.time()):
                    s.rollback()  # another worker took over, and will make these calls itself
                    return {"more": False}
                s.commit()
                pending = pending[len(batch):]
                if pending and time.monotonic() >= deadline:
                    prompt_queries.lease_update(s, run_id, token, lease="", lease_until=0.0)
                    s.commit()
                    return {"more": True}
        return finish("DONE")


def title(variant: dict) -> str:
    name = f"{variant['prompt_name']} v{variant['prompt_version']}" if variant.get("prompt_version") else "Draft"
    return f"{name} · {variant['model']}"


def experiments(run: PlaygroundRun, cells: dict[int, dict], name: str) -> list[PythonRun | PythonResult]:
    """One experiment per column, on the same examples and check, so any two can be compared on
    the existing experiment pages. The first column is the baseline of the others."""
    config, out = run.config, []
    variants, rows, check = config["variants"], config["rows"], config["check"]
    ids = [str(uuid4()) for _ in variants]
    dataset = config["dataset"]
    evaluators = [] if check == "none" else [check]
    for i, variant in enumerate(variants):
        results = [cells[n * len(variants) + i] for n in range(len(rows))]
        verdicts = [{True: "PASS", False: "FAIL", None: "INCOMPLETE"}[r["passed"]] for r in results]
        out.append(PythonRun(
            id=ids[i],
            project_id=run.project_id,
            name=name,
            status="DONE",
            total=len(rows),
            done=len(rows),
            passed=verdicts.count("PASS"),
            failed=verdicts.count("FAIL"),
            config={
                "dataset": dataset["name"],
                "dataset_version": dataset["version"],
                "dataset_digest": fingerprint(rows),
                "grading_digest": fingerprint({"playground_check": check}),
                "target": variant["model"],
                "version": title(variant),
                "evaluators": evaluators,
                "baseline_id": ids[0] if i else None,
                "include_content": True,
                "playground_run": run.id,
                "prompt": {k: variant.get(k) for k in ("prompt_name", "prompt_version", "settings")},
            },
        ))
        for n, (row, result, verdict) in enumerate(zip(rows, results, verdicts, strict=True)):
            out.append(PythonResult(run_id=ids[i], position=n, result={
                "position": n,
                "title": f"Example {n + 1}",
                "verdict": verdict,
                "input": _text(row["input"]),
                "output": _text(result.get("error") or result["output"]),
                "expected": "" if row.get("expected") is None else _text(row["expected"]),
                "latency_ms": result.get("latency_ms"),
                "cost_usd": result.get("cost_usd"),
                "attempts": 1,
                "category": row.get("category") or "",
                "messages": [],
                "tool_calls": result["tool_calls"],
                "scores": {check: result["passed"]} if evaluators else {},
            }))
    return out


def _text(value: Any) -> str:
    """Within the limits `POST /api/experiments/{id}/results` sets."""
    return (value if isinstance(value, str) else prompts.canonical(value))[:20_000]
