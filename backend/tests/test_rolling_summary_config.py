"""The workspace's rolling-summary budget: validation, defaults, and the settings API."""

from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker

from tracely.domain.evaluation.rolling_summary import budget_problem, summary_budget
from tracely.infrastructure.db import models
from tracely.infrastructure.db.base import Base

_TABLES = [
    models.Project.__table__, models.IngestKey.__table__, models.User.__table__,
    models.Membership.__table__, models.Organization.__table__, models.OrgMembership.__table__,
    models.Invitation.__table__, models.Evaluator.__table__, models.ProjectModel.__table__,
]


@pytest_asyncio.fixture
async def engine(tmp_path):
    """File-backed SQLite so the admin router's sync sessionmaker sees the same database."""
    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=_TABLES)
    yield eng
    await eng.dispose()


@pytest.fixture
def sync_db(tmp_path, monkeypatch, engine):
    sync_eng = create_engine(f"sqlite:///{tmp_path}/test.db")
    maker = sessionmaker(sync_eng)
    import tracely.api.routers.admin as admin_router

    monkeypatch.setattr(admin_router, "SyncSessionLocal", maker)
    yield maker
    sync_eng.dispose()


def test_budget_falls_back_to_defaults_per_field():
    b = summary_budget({"max_tokens": 8000}, default_max=16000, default_step=512)
    assert (b.max_tokens, b.step_max_tokens) == (8000, 512)
    # an unusable stored value never breaks a build — it reads as the default
    b = summary_budget({"max_tokens": "lots", "step_max_tokens": 10}, default_max=16000, default_step=512)
    assert (b.max_tokens, b.step_max_tokens) == (16000, 512)
    assert summary_budget(None, default_max=16000, default_step=512).max_tokens == 16000


@pytest.mark.parametrize("raw, needle", [
    ({"max_tokens": 100}, "between 2000 and 64000"),
    ({"max_tokens": 10**6}, "between 2000 and 64000"),
    ({"step_max_tokens": 5000}, "between 64 and 4000"),
    ({"max_tokens": 2000, "step_max_tokens": 3000}, "cannot exceed"),
    ({"max_tokens": True}, "integer"),
    ({"budget": 1}, "unknown keys"),
])
def test_budget_validation(raw, needle):
    assert needle in (budget_problem(raw) or "")


def test_default_budget_leaves_room_in_a_32k_decision_model():
    from tracely.config import Settings

    assert Settings().rolling_summary_max_tokens <= 16000


async def _owner_token(client) -> str:
    r = await client.post("/auth/register", json={"email": "owner@x.test", "password": "hunter2-pw"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


async def test_settings_api_roundtrip(client, sync_db):
    tok = await _owner_token(client)
    h = {"Authorization": f"Bearer {tok}"}
    r = await client.get("/api/project/rolling-summary-config", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["custom"] is False and r.json()["config"] == r.json()["defaults"]

    r = await client.put("/api/project/rolling-summary-config", headers=h,
                         json={"max_tokens": 12000, "step_max_tokens": 256})
    assert r.status_code == 200, r.text
    assert r.json()["config"] == {"max_tokens": 12000, "step_max_tokens": 256} and r.json()["custom"]

    bad = await client.put("/api/project/rolling-summary-config", headers=h, json={"max_tokens": 50})
    assert bad.status_code == 400 and "between" in bad.json()["detail"]

    # both fields omitted = back to the defaults
    r = await client.put("/api/project/rolling-summary-config", headers=h, json={})
    assert r.json()["custom"] is False


async def test_assistant_model_api_roundtrip(client, sync_db, monkeypatch):
    """Same settings shape for the assistant's model: the server default until a workspace picks
    its own, null resets, and the choices are listed under the assistant's own key scope."""
    from tracely.infrastructure.llm import provider

    monkeypatch.setattr(provider, "list_models", lambda: [
        {"id": "anthropic/claude-opus-5.5", "label": "Opus", "kind": "llm", "context_tokens": None},
        {"id": "typesafe/jev-1.14", "label": "Jev", "kind": "decision", "context_tokens": None},
    ])
    monkeypatch.setattr(provider, "is_decision_model", lambda m: m.startswith("typesafe/"))
    tok = await _owner_token(client)
    h = {"Authorization": f"Bearer {tok}"}

    r = await client.get("/api/project/assistant-model", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["custom"] is False and body["model"] == body["default"] == "anthropic/claude-sonnet-5.5"
    ids = [m["id"] for m in body["models"]]
    assert "anthropic/claude-sonnet-5.5" in ids  # the default is always choosable
    assert "typesafe/jev-1.14" not in ids  # classifiers can't hold a conversation

    r = await client.put("/api/project/assistant-model", headers=h, json={"model": "anthropic/claude-opus-5.5"})
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "anthropic/claude-opus-5.5" and r.json()["custom"]

    for bad in ("claude", "typesafe/jev-1.14"):
        r = await client.put("/api/project/assistant-model", headers=h, json={"model": bad})
        assert r.status_code == 400, bad

    r = await client.put("/api/project/assistant-model", headers=h, json={"model": None})
    assert r.json()["custom"] is False and r.json()["model"] == "anthropic/claude-sonnet-5.5"


async def test_an_unpriced_assistant_model_is_refused_on_our_credit(client, sync_db, monkeypatch):
    """With no key of its own the workspace's assistant spends OURS, and the per-conversation
    budget reads a model's price: `openrouter/auto` (price "-1") or an unlisted model costs 0.0 a
    turn, so the budget never trips. Refused at save; a workspace's own key may pick anything."""
    from tracely.infrastructure.llm import provider

    monkeypatch.setattr(provider.settings, "openrouter_api_key", "sk-ours")
    monkeypatch.setattr(provider.settings, "assistant_budget_usd", 1.0)
    monkeypatch.setattr(provider, "_models_cache", {"ts": __import__("time").monotonic(), "by_id": {
        "openrouter/auto": {"name": "Auto", "prompt_per_mtok": None, "completion_per_mtok": None},
    }})
    tok = await _owner_token(client)
    h = {"Authorization": f"Bearer {tok}"}

    for unpriced in ("openrouter/auto", "someone/not-in-the-catalog"):
        r = await client.put("/api/project/assistant-model", headers=h, json={"model": unpriced})
        assert r.status_code == 400, unpriced
        assert "no known price" in r.json()["detail"]
    r = await client.put("/api/project/assistant-model", headers=h, json={"model": "anthropic/claude-opus-5.5"})
    assert r.status_code == 200, r.text

    monkeypatch.setattr(provider, "_encrypted_key_for", lambda _p: "token")
    monkeypatch.setattr(provider, "_decrypt_project_key", lambda _t: "sk-theirs")
    r = await client.put("/api/project/assistant-model", headers=h, json={"model": "openrouter/auto"})
    assert r.status_code == 200, r.text
