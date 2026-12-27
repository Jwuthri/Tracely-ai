import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from test_span_store_pg import P, _span, store as store

from tracely.api.routers import production_scenarios as api
from tracely.infrastructure.db.models import Agent, Audit, AuditSeed, EvaluationCase
from tracely.infrastructure.spans import production_signals, reads, writer


def _row(trace, **kw):
    data = dict(
        trace_id=trace,
        agent_id="agent-private",
        spans=2,
        tools=1,
        failed=0,
        error=False,
        negative=False,
        eval=None,
        versions=1,
        input="private@email",
        output="secret",
    )
    return {**data, **kw}


def test_recurrence_counts_only_unambiguous_versions_without_exposing_identifiers():
    rows = [
        _row(str(i), eval="FAIL", version_key=v)
        for i, v in enumerate(["private1", "private1", "private2"])
    ]
    rows.append(_row("mixed", eval="FAIL", versions=2, version_key="private3"))
    [group] = api.candidates("p", rows)
    assert group["version_count"] == 2
    assert "private" not in str(group)


def test_patterns_include_outliers_and_group_only_same_agent():
    rows = [_row(str(i)) for i in range(5)] + [
        _row("long", spans=20, tools=6),
        _row("one", eval="FAIL"),
        _row("two", eval="FAIL", versions=2),
        _row("three", eval="FAIL", agent_id="other"),
        _row("four", negative=True, failed=1, refund=True),
    ]
    groups = api.candidates("p", rows)
    assert len(groups) == 4
    assert groups[0]["trace_ids"] == ["one", "two"]
    assert groups[0]["twin"] == "one"
    assert groups[1]["twin"] is None and "Unusually long trace" in groups[1]["reasons"]
    assert groups[-1]["reasons"] == ["Tool failure", "Negative feedback"]
    assert "refund" in groups[-1]["instruction"]
    assert "private" not in str(groups) and "secret" not in str(groups)
    assert api.candidates("other", rows)[0]["ref"] != groups[0]["ref"]


@pytest.mark.asyncio
async def test_review_scope_save_and_coverage(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for table in (Agent, Audit, AuditSeed, EvaluationCase):
        table.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(api, "SyncSessionLocal", factory)
    caller = SimpleNamespace(project_id="p")
    sample = [_row("one", negative=True)]

    async def scan(project):
        assert project == "p"
        return len(sample), api.candidates(project, sample)

    monkeypatch.setattr(api, "_scan", scan)
    with factory() as db:
        db.add(Agent(id="agent-private", project_id="p", slug="shop"))
        for key in ("p", "q"):
            db.add(Audit(id=key, name=key, project_id=key, agent_slug="shop"))
            db.add(
                EvaluationCase(
                    id=key,
                    project_id=key,
                    agent_id="agent-private",
                    source_trace_id="one",
                    status="PROMOTED",
                    input_digest="i",
                )
            )
        db.commit()
    report = await api.preview(caller)
    [group] = report["groups"]
    assert [a["id"] for a in report["audits"]] == ["p"]
    assert report["audits"][0]["agent_key"] == group["agent_key"]
    assert group["cases"] == [{"id": "p", "trace": "one", "status": "PROMOTED"}]
    approval = api.Approval(ref=group["ref"], audit_id="p")
    with pytest.raises(ValidationError):
        api.Approval(**approval.model_dump(), instruction="injected")
    with pytest.raises(HTTPException) as err:
        await api.approve(api.Approval(ref=group["ref"], audit_id="q"), caller)
    assert err.value.status_code == 404
    await api.approve(approval, caller)
    with pytest.raises(HTTPException) as err:
        await api.approve(approval, caller)
    assert err.value.status_code == 409
    assert (await api.preview(caller))["groups"][0]["seeds"] == [{"audit": "p", "enabled": False}]
    with factory() as db:
        [seed] = db.scalars(select(AuditSeed)).all()
        assert seed.instruction == group["instruction"]
        assert not seed.enabled and not seed.meta
    sample.clear()
    with pytest.raises(HTTPException) as err:
        await api.approve(approval, caller)
    assert err.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv("TRACELY_TEST_PG_URL"), reason="scratch PG not configured")
async def test_scan_excludes_mixed_samples_simulations_and_foreign_projects(store, monkeypatch):
    monkeypatch.setattr(production_signals, "POSTGRES", True)
    writer.insert_events(
        [
            _span(
                "eligible",
                "a",
                env="prod",
                type="TOOL",
                level="ERROR",
                name="refund_private",
                metadata={"tracely.metadata.feedback": "DOWN"},
            ),
            _span("mix", "b", env="prod"),
            _span("mix", "c", env="demo"),
            _span("sample", "d", env="prod", metadata={"tracely.sample": "true"}),
            _span("internal", "e", env="prod", scope_name="tracely.simulation"),
            _span("foreign", "f", env="prod", project_id="foreign"),
        ]
    )
    [result] = await production_signals.signals(
        P, ["eligible", "mix", "sample", "internal", "foreign"]
    )
    assert result["trace_id"] == "eligible"
    assert result["negative"] and result["failed"] == 1 and result["refund"]
    assert "private" not in str(result)

    monkeypatch.setattr(api, "async_reader", reads)
    monkeypatch.setattr(api, "advisory_score_names", AsyncMock(return_value=[]))
    count, groups = await api._scan(P)
    assert count == 1
    assert groups[0]["trace_ids"] == ["eligible"]
    assert "private" not in str(groups)
    assert "refund" in groups[0]["instruction"]
