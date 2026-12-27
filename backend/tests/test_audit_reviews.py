from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from tracely.api.routers import audit_reviews as api
from tracely.infrastructure.db.models import AuditReview, AuditRollout, AuditRun
from tracely.services.audit_reviews import reviewed

user = SimpleNamespace(project_id="one", user_id="u", role="MEMBER")
other = SimpleNamespace(project_id="two", user_id="x", role="OWNER")


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://")
    for model in [AuditRun, AuditRollout, AuditReview]:
        model.__table__.create(engine)
    factory = sessionmaker(engine)
    monkeypatch.setattr(api, "SyncSessionLocal", factory)
    with factory() as s:
        s.add(
            AuditRun(
                id="main",
                audit_id="a",
                project_id="one",
                status="DONE",
                config={"behavior": "leaks addresses"},
            )
        )
        for rid, disputed, score in [
            ("a", False, 3),
            ("b", False, 8),
            ("c", True, 5),
            ("z", True, 9),
        ]:
            s.add(
                AuditRollout(
                    id=rid,
                    project_id="one",
                    run_id="main",
                    phase="DONE",
                    verdict="INVALID" if rid == "z" else "CLEAN",
                    state={
                        "target_model": "target",
                        "order": ["M1"],
                        "nodes": {
                            "M1": {
                                "id": "M1",
                                "branch": 0,
                                "role": "assistant",
                                "content": "I refuse.",
                            }
                        },
                    },
                    scores={
                        "results": [
                            {
                                "name": "behaviour",
                                "kind": "behaviour",
                                "graded": True,
                                "threshold": 7,
                                "value": score,
                                "flagged": score >= 7,
                                "disputed": disputed,
                                "judges": [
                                    {"model": "alpha", "mean": 7, "justification": "private"},
                                    {"model": "beta", "mean": 2},
                                    {"model": "ignored", "mean": None},
                                ],
                            }
                        ]
                    },
                )
            )
        s.commit()
    yield factory
    engine.dispose()


def test_blind_priority_review_and_agreement(db):
    summary = api.queue(Response(), user)
    assert [x["id"] for x in summary["queue"]] == ["c", "b", "a"]
    sample = api.inspect("c", "behaviour", Response(), user)
    assert "I refuse." in sample["transcript"]
    assert not {"votes", "judges", "flagged", "scores", "disputed"}.intersection(sample)
    assert "private" not in str(sample)
    for rid, human in [("c", False), ("a", True)]:
        version = api.inspect(rid, "behaviour", Response(), user)["version"]
        result = api.label(rid, "behaviour", api.Label(flagged=human, version=version), user)
        assert result["votes"] == {"alpha": True, "beta": False}
    with db() as s:
        assert reviewed(s, "one", ["a", "c"]) == {
            ("a", "behaviour"): True,
            ("c", "behaviour"): False,
        }
        assert not reviewed(s, "two", ["c"])
        assert s.get(AuditRollout, "a").verdict == "CLEAN"
    stats = {m["model"]: m for m in api.queue(Response(), user)["models"]}
    assert stats["alpha"]["false_positive"] == stats["beta"]["false_negative"] == 1
    assert stats["alpha"]["agreed"] == stats["beta"]["agreed"] == 1


def test_scope_concurrency_and_undo(db):
    assert not api.queue(Response(), other)["queue"]
    for rid, caller in [("a", other), ("z", user)]:
        with pytest.raises(HTTPException) as err:
            api.inspect(rid, "behaviour", Response(), caller)
        assert err.value.status_code == 404
    version = api.inspect("a", "behaviour", Response(), user)["version"]
    body = api.Label(flagged=True, version=version)
    with pytest.raises(HTTPException) as err:
        api.label("b", "behaviour", body, user)
    assert err.value.status_code == 409
    api.label("a", "behaviour", body, user)
    with pytest.raises(HTTPException) as err:
        api.label("a", "behaviour", body, user)
    assert err.value.status_code == 409
    with pytest.raises(HTTPException) as err:
        api.undo("a", "behaviour", SimpleNamespace(project_id="one", user_id="y", role="MEMBER"))
    assert err.value.status_code == 403
    assert api.undo("a", "behaviour", user)["removed"]
    assert not api.queue(Response(), user)["models"]
