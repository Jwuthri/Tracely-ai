"""Attribute application costs separately from online evaluator estimates."""

from __future__ import annotations

from calendar import monthrange
from collections import defaultdict
from datetime import datetime

from tracely.infrastructure.llm import provider


def _empty() -> dict:
    return dict(reported_usd=0.0, estimated_usd=0.0, unpriced_calls=0, calls=0, tokens=0)


def _ranked(rows: dict[str, dict]) -> list[dict]:
    return sorted(
        rows.values(),
        key=lambda r: (
            -(r["reported_usd"] + r["estimated_usd"]),
            -r["tokens"],
            r.get("model", r.get("slug")),
        ),
    )


def summary(
    now: datetime,
    names: dict[str, str],
    app: list[dict],
    judges: list[dict],
    budget_cents: int | None,
) -> dict:
    application = _empty()
    gaps = {"missing_model": 0, "missing_tokens": 0, "missing_price": 0}
    agents, models = defaultdict(_empty), defaultdict(_empty)
    evaluation = {"estimated_usd": 0.0, "unpriced_runs": 0}
    app_usd = judge_usd = 0.0
    missing = priced = 0
    for row in app:
        if row["selected"]:
            for target in (application, agents[row["agent_id"]], models[row["model"]]):
                for key in application:
                    target[key] += float(row[key]) if key.endswith("_usd") else row[key]
            if not row["model"]:
                gaps["missing_model"] += row["unpriced_calls"]
            else:
                # Model and token data existed, but no price was stored at ingestion.
                # Today's rate catalog cannot reconstruct the historical cause.
                no_tokens = row.get("missing_tokens", 0)
                gaps["missing_tokens"] += no_tokens
                gaps["missing_price"] += row["unpriced_calls"] - no_tokens
            if row.get("split_calls"):
                for target in (agents[row["agent_id"]], models[row["model"]]):
                    cohort = target.setdefault("comparable", dict(input=0, output=0, calls=0, usd=0.0))
                    for field in ("input", "output", "calls"):
                        cohort[field] += row["split_" + field]
                    cohort["usd"] += float(row["split_usd"])
        if row["monthly"]:
            app_usd += float(row["reported_usd"]) + float(row["estimated_usd"])
            missing += row["unpriced_calls"]
            priced += row["calls"] - row["unpriced_calls"]

    for agent_id, row in agents.items():
        slug = names.get(agent_id, "Unknown agent" if agent_id else "Unassigned")
        row.update(agent_id=agent_id, slug=slug)
    for model, row in models.items():
        row["model"] = model or "Unspecified model"

    for row in judges:
        model = row["model"]
        usd = provider.estimate_cost_usd(model, row["input_tokens"], row["output_tokens"])
        unknown = 0 if provider.has_known_price(model) else row["runs"]
        if row["selected"]:
            evaluation["estimated_usd"] += usd
            evaluation["unpriced_runs"] += unknown
        if row["monthly"]:
            judge_usd += usd
            missing += unknown
            priced += row["runs"] - unknown

    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    elapsed = (now - month_start).total_seconds() / 86400
    forecast = None
    if elapsed >= 1 and priced:
        forecast = (app_usd + judge_usd) * monthrange(now.year, now.month)[1] / elapsed
    return {
        "application": application,
        "gaps": gaps,
        "agents": _ranked(agents),
        "models": _ranked(models),
        "evaluation": evaluation,
        "month": {
            "application_usd": app_usd,
            "evaluation_usd": judge_usd,
            "unpriced": missing,
            "forecast_usd": forecast,
            "budget_cents": budget_cents,
        },
    }
