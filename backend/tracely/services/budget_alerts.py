"""Hourly budget checks. Read usage only for workspaces with an enabled budget rule."""

from datetime import UTC, datetime

import structlog
from sqlalchemy import select

from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Monitor, Project
from tracely.infrastructure.llm import provider
from tracely.infrastructure.spans import spending
from tracely.services import alert_events, monitoring_service
from tracely.services.spending import summary

log = structlog.get_logger()


def warning(month: dict, sent: set[str]) -> tuple[str, set[str]] | None:
    budget = month["budget_cents"] / 100
    spend = month["application_usd"] + month["evaluation_usd"]
    forecast = month["forecast_usd"]
    milestones = set()
    if spend >= budget * .8 - 1e-9:
        milestones.add("80%")
    if forecast is not None and forecast > budget:
        milestones.add("forecast")
    if spend >= budget - 1e-9:
        milestones.update(("100%", "forecast"))
    new = milestones - sent
    if not new:
        return None

    if "100%" in new:
        reason = "Budget reached"
    elif "80%" in new:
        reason = "80% of budget reached"
    else:
        reason = "Projected over budget"
    text = f"{reason} · ${spend:,.2f} of ${budget:,.2f} spent this month (UTC)."
    if forecast is not None and forecast > budget:
        text += f" Month-end forecast ${forecast:,.2f}."
    if month["unpriced"]:
        text += f" Excludes {month['unpriced']} calls without prices."
    return text, sent | milestones


async def check_budgets() -> dict:
    now = datetime.now(UTC)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    period = start.strftime("%Y-%m")
    with SyncSessionLocal() as session:
        projects = session.execute(
            select(Project.id, Project.monthly_budget_cents)
            .join(Monitor, Monitor.project_id == Project.id)
            .where(
                Project.monthly_budget_cents > 0, Monitor.enabled.is_(True),
                Monitor.condition["type"].as_string() == "budget_warning",
            ).distinct()
        ).all()

    fired = errors = 0
    for pid, budget in projects:
        try:
            app, judges = await spending.usage(pid, start, start, now)
            with provider.use_project_key(pid):
                month = summary(now, {}, app, judges, budget)["month"]
            # Claim once under the project lock. Never hold it across notification I/O.
            with SyncSessionLocal() as session:
                project = session.get(Project, pid, with_for_update=True)
                if not project or project.monthly_budget_cents != budget:
                    continue
                prev = project.budget_notifications or {}
                sent = set(prev.get("sent", [])) if prev.get("period") == period else set()
                notice = warning(month, sent)
                if not notice:
                    continue
                text, marked = notice
                project.budget_notifications = {"period": period, "sent": sorted(marked)}
                session.commit()
            event = alert_events.budget_event(text, period)
            fired += monitoring_service.notify_event(pid, event)["fired"]
        except Exception:
            log.exception("budget_check_failed", project_id=pid)
            errors += 1
    return {"checked": len(projects), "fired": fired, "errors": errors}
