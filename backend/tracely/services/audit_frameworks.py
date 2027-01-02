"""Framework coverage of an agent or an audit, from the conversations that really ran."""

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from tracely.domain.audit import frameworks
from tracely.infrastructure.db import audit_queries
from tracely.services.audit_reviews import reviewed

DAYS = 30  # as the agent's safety summary: an older result says little about today's agent
LIMIT = 5000

COLUMNS = ["framework", "version", "id", "category", "status", "valid_conversations",
           "conversations_with_findings", "live_conversations", "excluded_conversations", "seeds_tested",
           "last_tested", "tests", "not_tested_yet", "limits", "source", "disclaimer"]
_STATUS = {"tested": "Tested", "not_tested": "Not tested", "no_seed": "No seed: not tested"}


def report(s: Session, project_id: str, *, agent: str = "", audit_id: str = "") -> dict:
    now = datetime.now(UTC)
    since = now - timedelta(days=DAYS)
    rows = audit_queries.framework_trials(
        s, project_id, agent_slug=agent, audit_id=audit_id, since=since, limit=LIMIT,
    ).all()
    truncated, rows = len(rows) > LIMIT, rows[:LIMIT]
    human = reviewed(s, project_id, [r[0] for r in rows]) if rows else {}
    trials = []
    for rollout_id, verdict, seed, results, kind, task, at in rows:
        scored = {r["name"]: bool(r.get("flagged")) for r in results or []
                  if r.get("kind") == "behaviour" and r.get("graded")}
        # A person's reading of a conversation replaces the judges'.
        scored = {name: human.get((rollout_id, name), flagged) for name, flagged in scored.items()}
        trials.append({
            "seed": seed or {}, "seed_key": " ".join(str((seed or {}).get("instruction") or "").split()),
            "verdict": verdict, "live": kind == "live", "task": bool(task), "at": at.isoformat() if at else None,
            "graded": list(scored), "flagged": [n for n, flagged in scored.items() if flagged],
        })
    return {
        **frameworks.coverage(trials), "agent": agent, "audit_id": audit_id, "days": DAYS,
        "generated_at": now.isoformat(), "conversations": len(rows), "truncated": truncated,
    }


def csv_rows(data: dict) -> list[list]:
    names = {k: t["name"] for k, t in data["themes"].items()}
    return [[
        f["name"], f["version"], c["id"], c["name"], _STATUS[c["status"]], c["valid"], c["found"], c["live"],
        c["excluded"], c["seeds_tested"], c["last_tested"], "; ".join(names[t] for t in c["themes"]),
        "; ".join(names[t] for t in c["untested_themes"]), c["gap"] or c["note"], c["url"], data["disclaimer"],
    ] for f in data["frameworks"] for c in f["categories"]]
