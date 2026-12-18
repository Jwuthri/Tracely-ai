"""Judge-vs-human calibration math (pure).

Given human labels on judge verdicts (each carries the judge's verdict snapshot + the human's
verdict), compute per-evaluator agreement and the two error directions a reviewer cares about:

- **false_pass** — the judge said PASS-ish but the human says FAIL (a missed failure; the dangerous
  one for a merge gate).
- **false_fail** — the judge said FAIL but the human says PASS-ish (an over-flag; noisy gate).

Each direction has its own denominator: `human_fail` (the runs the human failed — a miss rate is
false_pass / human_fail) and `human_pass`. `judge_pass` counts the labeled runs the judge passed,
the only runs on which a miss can show up. Without these, "0 missed" cannot be told apart from
"no miss could have been seen", which is common: the queue's Fails filter serves only runs the
judge failed, where a miss is impossible by construction.

No I/O. The service fetches annotations (Postgres) + the evaluator catalog (ClickHouse) and feeds the
rows here; the router serializes the result.
"""

from __future__ import annotations

FAIL = "FAIL"


def _norm(v: object) -> str:
    return str(v or "").strip().upper()


def _is_fail(v: object) -> bool:
    return _norm(v) == FAIL


def evaluator_agreement(rows: list[dict]) -> dict:
    """Agreement for ONE evaluator's labels. `rows` items need `judge_verdict` + `human_verdict`.
    Returns counts + agreement fraction (0..1), the two confusion directions and their
    denominators."""
    labeled = len(rows)
    human_fail = sum(1 for r in rows if _is_fail(r.get("human_verdict")))
    judge_pass = sum(1 for r in rows if not _is_fail(r.get("judge_verdict")))
    agree = sum(1 for r in rows if _norm(r.get("judge_verdict")) == _norm(r.get("human_verdict")))
    false_pass = sum(
        1 for r in rows if _is_fail(r.get("human_verdict")) and not _is_fail(r.get("judge_verdict"))
    )
    false_fail = sum(
        1 for r in rows if _is_fail(r.get("judge_verdict")) and not _is_fail(r.get("human_verdict"))
    )
    return {
        "labeled": labeled,
        "agree": agree,
        "agreement": (agree / labeled) if labeled else 0.0,
        "false_pass": false_pass,
        "false_fail": false_fail,
        "human_fail": human_fail,
        "human_pass": labeled - human_fail,
        "judge_pass": judge_pass,
    }


def agreement_by_evaluator(annotations: list[dict]) -> dict[str, dict]:
    """Group annotations by `score_name` → per-evaluator agreement stats."""
    groups: dict[str, list[dict]] = {}
    for a in annotations:
        groups.setdefault(a.get("score_name") or "", []).append(a)
    return {name: evaluator_agreement(rows) for name, rows in groups.items()}


def merge_catalog_with_agreement(catalog: list[dict], annotations: list[dict]) -> list[dict]:
    """Join the evaluator catalog (every judge that produced verdicts) with its agreement stats, so
    the calibration view lists all evaluators — labeled or not (unlabeled → labeled=0)."""
    stats = agreement_by_evaluator(annotations)
    empty = {"labeled": 0, "agree": 0, "agreement": 0.0, "false_pass": 0, "false_fail": 0,
             "human_fail": 0, "human_pass": 0, "judge_pass": 0}
    out = []
    for ev in catalog:
        out.append({**ev, **stats.get(ev["name"], empty)})
    return out
