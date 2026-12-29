from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from tracely.api.routers import agent_twins as api
from tracely.infrastructure.db.models import Agent
from tracely.infrastructure.db.twins import Twin


@pytest.fixture
def setup(tmp_path, monkeypatch):
    engine = create_engine(
        "sqlite:///" + str(tmp_path / "twins"),
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    for table in (Agent, Twin):
        table.__table__.create(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(api, "SyncSessionLocal", sessions)
    with sessions() as s:
        s.add_all([Agent(id="id-" + p, slug="refund", project_id=p) for p in ("p", "q")])
        s.commit()
    rows = [dict(trace_id="private", agent_id="id-p"), dict(trace_id="skip", agent_id="id-q")]
    monkeypatch.setattr(api.async_reader, "traces_overview", AsyncMock(return_value=rows))
    records = [
        dict(
            trace_id="private",
            versions=1,
            tools=111,
            refund=True,
            booking=False,
            orders=False,
            failed=1,
            error=False,
            tool_set=["sensitive"],
        )
    ]
    monkeypatch.setattr(api, "signals", AsyncMock(return_value=records))
    yield SimpleNamespace(project_id="p")
    engine.dispose()


def body(**changes):
    variant = dict(tier="Standard", memory="First", policy="Immediate", write=True)
    data = dict(agent="refund", revision=0, refresh=True, stress=False, variants=[variant] * 3)
    return api.Plan(**{**data, **changes})


async def test_create_isolated_and_edit(setup):
    result = await api.update(body(), setup)
    api.signals.assert_awaited_once_with("p", ["private"], timing=True)
    assert result["profile"] == [dict(kind="Refund", tools=5, fault=True, count=1)]
    assert "private" not in str(result) and "sensitive" not in str(result)
    assert api.read("refund", setup) == result
    assert api.read("refund", SimpleNamespace(project_id="q")) is None
    with pytest.raises(HTTPException, match="registered"):
        api.read("refund", SimpleNamespace(project_id="foreign"))
    updated = await api.update(body(revision=1, refresh=False, stress=True), setup)
    assert updated["revision"] == 2 and updated["stress"]
    assert updated["captured"] == result["captured"]
    api.signals.assert_awaited_once()
    with pytest.raises(HTTPException, match="changed"):
        await api.update(body(revision=1, refresh=False), setup)
    assert api.read("refund", setup) == updated


async def test_no_capture_or_empty_refresh(setup):
    with pytest.raises(HTTPException, match="Capture"):
        await api.update(body(refresh=False), setup)
    original = await api.update(body(), setup)
    api.signals.return_value[0]["versions"] = 2
    with pytest.raises(HTTPException, match="No eligible"):
        await api.update(body(revision=1), setup)
    assert api.read("refund", setup) == original
    with pytest.raises(ValidationError):
        body(profile=[{"kind": "Forged"}])
    with pytest.raises(ValidationError):
        body(variants=[])
