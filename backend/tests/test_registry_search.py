"""⌘K's registry half is a substring search: what a person types is literal. `50%` used to be a
LIKE pattern meaning "contains 50", and `_` matched any one character."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from tracely.infrastructure.db import models
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.base import Base


@pytest.fixture
def db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(
        eng,
        tables=[
            models.FailureCluster.__table__, models.EvaluationCase.__table__,
            models.GateRun.__table__,
        ],
    )
    with Session(eng) as s:
        for cid, title in (("c1", "refund 50% off"), ("c2", "refund 500 items"), ("c3", "a_b"),
                           ("c4", "axb"), ("c5", "path\\to")):
            s.add(models.EvaluationCase(
                id=cid, project_id="p1", agent_id="a1", title=title, input_digest=cid,
                status="PROMOTED",
            ))
        s.commit()
        yield s
    eng.dispose()


def _titles(db, q):
    return sorted(r["label"] for r in repo.search_registry(db, "p1", q) if r["type"] == "case")


@pytest.mark.parametrize(
    "q,expected",
    [
        ("50%", ["refund 50% off"]),
        ("a_b", ["a_b"]),
        ("\\", ["path\\to"]),
        ("REFUND", ["refund 50% off", "refund 500 items"]),  # still case-insensitive
    ],
)
def test_wildcards_are_literal(db, q, expected):
    assert _titles(db, q) == expected
