from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException, Response
from test_audit_reviews import db as db, other, user

from tracely.api.routers import judge_monitor as api


@pytest.fixture
def records(db, monkeypatch):
    monkeypatch.setattr(api, "SyncSessionLocal", db)
    monkeypatch.setattr(api, "resolve_rate", lambda m: (1, 2) if m == "alpha" else (None, 2))
    with db() as s:
        for model in (api.JudgeReference, api.ConsensusVote):
            model.__table__.create(s.get_bind())
        for i, name in enumerate("abc"):
            t = s.get(api.AuditRollout, name)
            t.finished_at = datetime.now(UTC) - timedelta(days=30 * i + 1)
            for reviewer in ("first", "second"):
                s.add(
                    api.ConsensusVote(
                        project_id="one",
                        rollout_id=name,
                        dimension="behaviour",
                        votes={"alpha": True, "beta": False},
                        flagged=name != "b",
                        reviewer=reviewer,
                    )
                )
        s.commit()
    return db


def report(caller=user, version=None):
    response = Response()
    data = api.monitor(response, version, caller)
    assert "no-store" in response.headers["Cache-Control"]
    return data


def test_reference_scope_snapshot_and_retention(records):
    data = report()
    assert [g["period"] for g in data["groups"]] == [0, 1, 2]
    assert all(key not in str(data) for key in ("private", "reviewer", "first", "transcript"))
    assert data["prices"] == {"alpha": 0.012, "beta": None}
    assert not report(other)["groups"]
    freeze = api.Freeze(digest=data["digest"])
    assert api.freeze(freeze, user) == {"version": 1}
    for caller in (user, other):
        with pytest.raises(HTTPException) as exc:
            api.freeze(freeze, caller)
        assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        report(other, 1)
    assert exc.value.status_code == 404
    with records() as s:
        s.get(api.ConsensusVote, ("a", "behaviour", "first")).flagged = False
        s.get(api.ConsensusVote, ("b", "behaviour", "second")).votes = {"alpha": False}
        s.commit()
    assert report(version=1)["groups"] == data["groups"]
    assert [g["period"] for g in report()["groups"]] == [2]
    with pytest.raises(HTTPException) as exc:
        api.freeze(freeze, user)
    assert exc.value.status_code == 409
    assert api.freeze(api.Freeze(digest=report()["digest"]), user) == {"version": 2}
    assert [v["version"] for v in report()["versions"]] == [2, 1]


def test_independent_vote_overrides_shared_and_ineligible_rows_excluded(records):
    with records() as s:
        s.add(
            api.AuditReview(
                project_id="one",
                rollout_id="a",
                dimension="behaviour",
                flagged=False,
                reviewer="first",
                votes={"alpha": False},
            )
        )
        s.get(api.AuditRollout, "b").finished_at = datetime.now(UTC) - timedelta(days=121)
        s.get(api.AuditRollout, "c").phase = "JUDGING"
        s.commit()
    assert report()["groups"] == [
        dict(
            audit="a",
            dimension="behaviour",
            period=0,
            n=1,
            truth=True,
            panel={"alpha": True, "beta": False},
        )
    ]
