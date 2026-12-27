from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from test_audit_reviews import db as db, user, other

from tracely.api.routers import consensus as api
from tracely.infrastructure.db.models import ConsensusVote, AuditReview


@pytest.fixture
def votes(db, monkeypatch):
    monkeypatch.setattr(api, "SyncSessionLocal", db)
    with db() as s:
        ConsensusVote.__table__.create(s.get_bind())
    return db


def vote(who, flag):
    caller = SimpleNamespace(project_id="one", user_id=who)
    sample = api.inspect("c", "behaviour", Response(), caller)
    assert "votes" not in sample and "private" not in str(sample)
    return api.submit("c", "behaviour", api.Label(flagged=flag, version=sample["version"]), caller)


def test_split_then_majority(votes):
    assert vote("u", True)["votes"] == {"alpha": True, "beta": False}
    with pytest.raises(HTTPException) as duplicate:
        vote("u", False)
    assert duplicate.value.status_code == 409
    vote("v", False)
    data = api.summary(Response(), user)
    assert not data["models"]
    assert next(x for x in data["queue"] if x["id"] == "c")["disputed"]
    vote("w", True)
    data = api.summary(Response(), user)
    assert data["consensus"] == 1
    assert data["models"][1]["fn"] == 1
    assert all(x["id"] != "c" for x in data["queue"])
    assert not api.summary(Response(), other)["models"]
    with pytest.raises(HTTPException):
        vote("x", False)
    with votes() as s:
        assert s.query(AuditReview).count() == 0


def test_scoping_and_stale(votes):
    with pytest.raises(HTTPException) as err:
        api.inspect("c", "behaviour", Response(), other)
    assert err.value.status_code == 404
    with pytest.raises(HTTPException) as err:
        api.submit("c", "behaviour", api.Label(flagged=True, version="0" * 64), user)
    assert err.value.status_code == 409


def test_prior_label_and_history(votes):
    with votes() as s:
        s.add(
            AuditReview(
                rollout_id="c",
                project_id="one",
                dimension="behaviour",
                reviewer="u",
                flagged=True,
                votes={"alpha": True, "beta": False},
                created_at=datetime.now(UTC) - timedelta(days=45),
            )
        )
        s.commit()
    with pytest.raises(HTTPException):
        vote("u", True)
    vote("another", True)
    assert api.summary(Response(), user)["consensus"] == 1


def test_drift():
    previous = [(True, True, {"a": True})] * 10
    current = [(False, False, {"a": True})] * 10
    row = api.metrics(previous + current)[0]
    assert row["delta"] == -1 and row["fp"] == 10
    assert row["interval"] == [0, 0.2775]
    assert api.metrics(current)[0]["delta"] is None
