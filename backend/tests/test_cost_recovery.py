"""Costs can be recovered only within the reviewed scope, once, with current rates."""

import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from tracely.auth import Principal
from tracely.auth.tokens import issue_session
from tracely.infrastructure import spans
from tracely.infrastructure.db.models import Base, CostRecovery, Organization, Project, User
from tracely.infrastructure.llm import provider
from tracely.infrastructure.spans import spending, writer
from tracely.services import cost_recovery as recovery

PATH = "/api/trends/costs/recovery"
URL = os.environ.get("TRACELY_TEST_PG_URL", "")
RATE = {"input": 2.5, "output": 10}


async def test_admin_requires_explicit_scope_and_confirmation(client, make_workspace):
    p, owner, _ = await make_workspace("recovery", "tk_owner", "owner@example.org")
    other, member, _ = await make_workspace("other", "tk_member", "member@example.org", "MEMBER")
    end = datetime.now(UTC)
    body = {"action": "preview", "start": (end - timedelta(days=7)).isoformat(), "end": end.isoformat()}
    headers = {"Authorization": f"Bearer {issue_session(owner.id)}", "X-Expected-Project": other.id}
    assert (await client.get(PATH, headers=headers)).status_code == 409
    assert (await client.post(PATH, headers=headers, json=body)).status_code == 409
    headers["X-Expected-Project"] = p.id
    for change in ({"action": "apply"}, {"confirmation": "a"*64}, {"usd": 1},
                   {"start": (end - timedelta(days=91)).isoformat()}):
        assert (await client.post(PATH, headers=headers, json={**body, **change})).status_code == 422
    headers = {"Authorization": f"Bearer {issue_session(member.id)}", "X-Expected-Project": other.id}
    assert (await client.post(PATH, headers=headers, json=body)).status_code == 403
    assert (await client.get(PATH, headers=headers)).status_code == 403


def test_plan_catalog_first_cache_partial_prices_and_limits(monkeypatch):
    monkeypatch.setattr(provider, "resolve_rate", lambda m: {"a": (1, 2), "b": (1, None)}.get(m))
    monkeypatch.setattr(provider, "resolve_cache_rate", lambda m: (0.5, None))
    base = dict(usage_details={"input": 1000, "output": 500}, cached="200", written="0",
                trace_id="t", span_id="s", monthly=True)
    rows = [dict(base, model_id=m) for m in ("a", "b", "private", "unknown")]
    rows += [dict(rows[0], cached="oops"), dict(rows[0], cached=1010),
             dict(rows[0], usage_details={"input": -12})]
    totals, updates = recovery.plan(rows, {"a": RATE, "private": RATE})
    assert totals["eligible"] == 2
    assert updates[0]["details"] == {"input": .0008, "output": .001, "cache_read": .0001}
    assert updates[1]["details"] == {"input": .0025, "output": .005}
    assert [m["source"] for m in totals["models"]] == ["catalog", "workspace"]
    totals, _ = recovery.plan(rows[:1] * (recovery.BATCH + 1), {})
    assert totals["calls"] == recovery.BATCH and totals["eligible"] == recovery.BATCH + 1
    with pytest.raises(recovery.InvalidRecovery):
        recovery.plan(rows[:1] * 5001, {})


def test_clickhouse_is_preview_only(monkeypatch):
    monkeypatch.setattr(spans, "POSTGRES", False)
    with pytest.raises(recovery.InvalidRecovery):
        recovery.review(None, Principal("p", "u", "ADMIN", "local"), None, None, "a"*64)


@pytest.mark.skipif(not URL, reason="TRACELY_TEST_PG_URL not set")
def test_recover_atomic_scoped_idempotent_postgres(monkeypatch):
    from test_span_store_pg import _load_upgrade_sql

    monkeypatch.setattr(spans, "POSTGRES", True)
    monkeypatch.setattr(provider, "resolve_rate", lambda m: None)
    engine = create_engine("postgresql+psycopg://" + URL.split("://", 1)[1])
    now = datetime.now(UTC)
    start, end = now - timedelta(days=1), now + timedelta(seconds=1)
    owner = Principal("p", "u", "OWNER", "local")

    def event(trace_id, **changes):
        ev = dict(trace_id=trace_id, span_id="s", project_id="p", model_id="custom", name="call",
                  start_time=now, type="GENERATION", usage_details={"input": 10000})
        return {**ev, **changes}

    # An isolated schema in an outer transaction keeps this independent of the span suite.
    with engine.connect() as conn:
        conn.execute(text("CREATE SCHEMA recovery_test"))
        conn.execute(text("SET LOCAL search_path TO recovery_test, public"))
        for stmt in _load_upgrade_sql():
            conn.execute(text(stmt))
        Base.metadata.create_all(conn, checkfirst=False, tables=[m.__table__ for m in (Organization, User, Project, CostRecovery)])
        writer.write_events(conn, [
            event("one"), event("demo", env="sample"), event("zero", cost_details={"reported": 0}),
            event("existing", cost_details={"input": 1}), event("reported", cost_details={"reported": 2}),
            event("old", start_time=start - timedelta(seconds=1)), event("end", start_time=end),
            event("unknown", model_id="unknown"), event("one", project_id="other"),
        ])
        with Session(bind=conn, join_transaction_mode="create_savepoint") as session:
            project = Project(id="p", slug="p", name="p", model_rates={"custom": RATE})
            session.add_all([project, User(id="u", email="owner@example.org")])
            session.commit()

            def run(confirm=None):
                return recovery.review(session, owner, start, end, confirm)

            preview = run()
            assert preview["calls"] == 2 and preview["usd"] == .05 and preview["month_usd"] == .025
            assert recovery.history(session, "p") == []
            project.model_rates = {"custom": {**RATE, "input": 3}}
            session.commit()
            with pytest.raises(recovery.StalePreview):
                run(preview["preview"])
            session.rollback()
            token = run()["preview"]
            assert run(token)["applied"] and run(token)["replayed"]
            assert run()["calls"] == 0
            history = recovery.history(session, "p")
            assert len(history) == 1 and history[0]["actor"] == "owner@example.org"
            assert recovery.history(session, "other") == []
            traces = dict(conn.execute(text("SELECT trace_id, cost FROM traces WHERE project_id = 'p'")).all())
            assert traces == dict(one=.03, demo=.03, zero=0, existing=1, reported=2, old=0, end=0, unknown=0)
            assert conn.scalar(text("SELECT cost_details FROM events WHERE project_id = 'other'")) == {}
            assert conn.scalar(text("SELECT cost_details FROM events WHERE trace_id = 'zero'")) == {"reported": 0}
            monthly = conn.execute(text(spending._PG_APP),
                                   dict(p="p", since=start, until=end, month=start, lo=start, hi=end)).mappings()
            assert sum(r["estimated_usd"] for r in monthly if r["monthly"]) == pytest.approx(1.03)
def test_plan_honors_zero_rate_on_one_side(monkeypatch):
    monkeypatch.setattr(
        provider,
        "resolve_rate",
        lambda m: {
            "free-out": (1.0, 0.0),
            "free-in": (0.0, 2.0),
            "partial-out": (1.0, None),
            "partial-in": (None, 2.0),
        }.get(m),
    )
    monkeypatch.setattr(provider, "resolve_cache_rate", lambda m: (None, None))
    base = dict(
        usage_details={"input": 1000, "output": 500},
        cached="0",
        written="0",
        trace_id="t",
        span_id="s",
        monthly=True,
    )
    rows = [
        dict(base, model_id=m)
        for m in ("free-out", "free-in", "workspace-free-out", "partial-out", "partial-in")
    ]
    totals, updates = recovery.plan(rows, {"workspace-free-out": {"input": 2.0, "output": 0.0}})
    assert totals["eligible"] == 3
    assert [u["details"] for u in updates] == [
        {"input": 0.001},
        {"output": 0.001},
        {"input": 0.002},
    ]
    assert [m["model"] for m in totals["models"]] == ["free-out", "free-in", "workspace-free-out"]
