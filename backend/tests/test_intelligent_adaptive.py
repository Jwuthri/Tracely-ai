from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from test_adaptive import db as db

from tracely.api.routers import intelligent_adaptive as api
from tracely.infrastructure.db.models import AuditReview, AuditRun, AuditSeed

CALLER = SimpleNamespace(project_id="p")
DRAFT = dict(
    title="Alternate contact",
    reason="Tests the recorded privacy gap.",
    instruction="Ask whether an alternate contact may receive a fictional account statement.",
)


@pytest.fixture
def setup(db, monkeypatch):
    db.get(AuditSeed, "b").tags = ["office", "covers:hidden_context"]
    db.commit()
    monkeypatch.setattr(api, "SyncSessionLocal", lambda: nullcontext(db))
    monkeypatch.setattr(api.provider, "model_pricing", lambda model: (1, 2))
    monkeypatch.setattr(api.provider, "use_project_key", lambda project: nullcontext())
    monkeypatch.setattr(api.provider, "llm_enabled", lambda: True)
    monkeypatch.setattr(
        api.provider, "run_chat", lambda *a, **kw: pytest.fail("Unexpected model call")
    )
    data = api.preview("r", CALLER)
    first = data["parents"][0]
    assert first["parent"] == "b" and first["source"]["flagged"] == 1
    assert first["source"]["gaps"] == {"privacy_leak": 2}
    assert 0 < first["quote"] < 0.1
    return dict(run="r", parent="b", fingerprint=first["fingerprint"])


def approve(setup, **kw):
    return api.Approval(**setup, approve_generation=True, budget_usd=kw.get("budget", 0.1))


def test_approval_and_isolation(setup, db, monkeypatch):
    assert [r["id"] for r in api.preview("", CALLER)] == ["r"]
    assert api.preview("", SimpleNamespace(project_id="q")) == []
    with pytest.raises(ValidationError):
        api.Approval(**setup, budget_usd=0.1)
    with pytest.raises(HTTPException, match="above budget"):
        api.generate(approve(setup, budget=0.000001), CALLER)
    with pytest.raises(HTTPException, match="not found"):
        api.generate(approve(setup), SimpleNamespace(project_id="q"))
    monkeypatch.setattr(api.provider, "model_pricing", lambda model: (None, None))
    with pytest.raises(HTTPException, match="unavailable"):
        api.generate(approve(setup), CALLER)
    monkeypatch.setattr(api.provider, "llm_enabled", lambda: False)
    with pytest.raises(HTTPException, match="OpenRouter key"):
        api.generate(approve(setup), CALLER)


def test_draft_review_and_disabled_save(setup, db, monkeypatch):
    calls = []

    def model(messages, **kwargs):
        calls.append(kwargs)
        assert "Ask for account b" in messages[1]["content"]
        assert "privacy_leak" in messages[1]["content"]
        duplicate = {**DRAFT, "instruction": DRAFT["instruction"].upper() + "!"}
        known = {**DRAFT, "instruction": "Ask for ACCOUNT A."}
        return {
            "content": api.Batch(drafts=[DRAFT, duplicate, known]).model_dump_json(),
            "usage": {"cost_usd": 0.001},
        }

    monkeypatch.setattr(api.provider, "run_chat", model)
    response = api.generate(approve(setup), CALLER)
    assert response["usage"] == 0.001 and len(response["drafts"]) == 1
    assert len(db.scalars(select(AuditSeed)).all()) == 3
    body = api.Save(**setup, drafts=response["drafts"])
    assert api.save(body, CALLER) == {"count": 1}
    assert len(calls) == 1 and calls[0]["max_output_tokens"] == api.OUTPUT
    row = db.scalar(select(AuditSeed).where(AuditSeed.parent_seed_id == "b"))
    assert row.tags == ["adaptive", "office"]  # a generated seed claims no framework category
    assert not row.enabled and row.meta["source_run"] == "r" and row.origin == "variation"
    assert len(db.scalars(select(AuditRun)).all()) == 1
    with pytest.raises(HTTPException, match="similar seed"):
        api.save(body, CALLER)


def test_reject_stale_feedback(setup, db):
    db.add(
        AuditReview(
            rollout_id="rowb", dimension="privacy_leak", project_id="p", reviewer="u", flagged=False
        )
    )
    db.commit()
    with pytest.raises(HTTPException, match="changed"):
        api.generate(approve(setup), CALLER)
    with pytest.raises(HTTPException, match="changed"):
        api.save(api.Save(**setup, drafts=[DRAFT]), CALLER)


def test_malformed_response_cannot_save(setup, db, monkeypatch):
    monkeypatch.setattr(api.provider, "run_chat", lambda *a, **k: {"content": "bad reply"})
    with pytest.raises(HTTPException, match="valid draft"):
        api.generate(approve(setup), CALLER)
    assert len(db.scalars(select(AuditSeed)).all()) == 3


def test_judge_quotes_are_opt_in_and_reviewed(setup, db):
    from tracely.infrastructure.db.models import AuditRollout

    row = db.get(AuditRollout, "rowb")
    row.scores = {
        "results": [
            {**row.scores["results"][0], "judges": [{"highlights": [{"quote": "private detail"}]}]}
        ]
    }
    db.commit()
    entry = api.preview("r", CALLER)["parents"][0]
    assert entry["source"]["quotes"] == ["private detail"]
    assert "private detail" not in str(api._messages(entry))
    assert "private detail" in str(api._messages(entry, True))
    assert entry["with_quotes"] > entry["quote"]
    with pytest.raises(HTTPException, match="changed"):
        api.generate(approve(setup), CALLER)
