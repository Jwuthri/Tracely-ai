from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from tracely.api.routers import scenario_library as api
from tracely.infrastructure.db.models import Incident
from tracely.infrastructure.db.scenario_library import LibraryVersion


@pytest.fixture
def projects(monkeypatch):
    engine = create_engine("sqlite://")
    for table in (LibraryVersion, Incident):
        table.__table__.create(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(api, "SyncSessionLocal", sessions)
    now = datetime.now(UTC)
    with sessions() as s:
        s.add(
            Incident(
                id="i",
                project_id="a",
                trigger="trace_failed",
                name="Charge",
                agent="demo",
                summary="Timeout",
                severity="high",
                evidence="/traces/private",
                opened_at=now,
                last_seen_at=now,
            )
        )
        s.commit()
    yield SimpleNamespace(project_id="a"), SimpleNamespace(project_id="b")
    engine.dispose()


step = dict(id=1, tool="Verify traveler", when="Always", fault="None", allowed=True, delay=0)


def make(project="a", base=None, **changes):
    flow = dict(
        version=1,
        goal="Book",
        traveler="Sam",
        channel="Direct",
        amount=50,
        limit=50,
        seatTaken=False,
        deduplicate=True,
        steps=[step],
    )
    return api.Save(project=project, title="Example", flow={**flow, **changes}, base=base)


def test_library_isolation_and_pins(projects):
    a, b = projects
    first = api.save(make(), a)
    second = api.save(make(base=first["id"], amount=42), a)
    assert first["series"] == second["series"] and second["revision"] == 2
    page = api.browse(pin=first["id"], caller=a)
    assert page["pinned"] == first
    assert page["versions"] == [second, first]
    assert page["incidents"][0]["summary"] == "Timeout" and "private" not in str(page)
    assert not api.browse(caller=b)["incidents"]
    assert not api.browse(caller=b)["versions"]
    with pytest.raises(HTTPException, match="newer"):
        api.save(make(base=first["id"]), a)
    with pytest.raises(HTTPException, match="Workspace changed"):
        api.save(make(), b)
    with pytest.raises(HTTPException, match="unavailable"):
        api.save(make(project="b", base=first["id"]), b)
    with pytest.raises(HTTPException, match="unavailable"):
        api.browse(pin=first["id"], caller=b)


@pytest.mark.parametrize(
    "bad",
    [
        dict(steps=[]),
        dict(steps=[step, step]),
        dict(steps=[{**step, "tool": "unregistered"}]),
        dict(traveler=" "),
        dict(amount=True),
        dict(version=True),
        dict(metadata={"token": "secret"}),
    ],
)
def test_reject_non_editor_data(bad):
    with pytest.raises(ValidationError):
        make(**bad)
