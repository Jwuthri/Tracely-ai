"""A workspace's own model list: search OpenRouter's catalog, add a model, see it in every
picker, remove it. The catalog is a recorded fixture (`fixtures/openrouter_models.json`), served
through a fake `httpx` — nothing here reaches openrouter.ai."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker

from tracely.infrastructure.db import models
from tracely.infrastructure.db.base import Base
from tracely.infrastructure.llm import provider

_FIXTURE = Path(__file__).parent / "fixtures" / "openrouter_models.json"
_TABLES = [
    models.Project.__table__, models.IngestKey.__table__, models.User.__table__,
    models.Membership.__table__, models.Organization.__table__, models.OrgMembership.__table__,
    models.Invitation.__table__, models.Evaluator.__table__, models.ProjectModel.__table__,
]


@pytest.fixture
def catalog(monkeypatch):
    """Load the recorded catalog through `_openrouter_models`' own parser, via a fake `httpx`."""
    requested: list[str] = []

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return json.loads(_FIXTURE.read_text())

    def _get(url, *a, **kw):
        requested.append(url)
        return _Resp()

    fake_httpx = types.ModuleType("httpx")
    fake_httpx.get = _get  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "httpx", fake_httpx)
    monkeypatch.setattr(provider, "_models_cache", {"ts": 0.0, "by_id": None})
    return requested


@pytest_asyncio.fixture
async def engine(tmp_path):
    """File-backed SQLite so the routers' sync sessionmaker sees the same database."""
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
    import tracely.api.routers.evaluators as evaluators_router
    import tracely.api.routers.models as models_router

    for mod in (admin_router, evaluators_router, models_router):
        monkeypatch.setattr(mod, "SyncSessionLocal", maker)
    yield maker
    sync_eng.dispose()


async def _owner(client) -> dict:
    r = await client.post("/auth/register", json={"email": "owner@x.test", "password": "hunter2-pw"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


# ── the catalog search ───────────────────────────────────────────────────────
def test_search_matches_id_name_and_vendor(catalog):
    hits, total = provider.search_catalog("qwen")
    assert total == 2 and {h["id"] for h in hits} == {"qwen/qwen3.7-vl", "qwen/qwen3-32b"}
    # every word must match, in any of id / name / vendor
    assert [h["id"] for h in provider.search_catalog("qwen VL")[0]] == ["qwen/qwen3.7-vl"]
    assert [h["id"] for h in provider.search_catalog("DeepSeek")[0]] == ["deepseek/deepseek-v4"]
    assert catalog and all(u.endswith("/models") for u in catalog)  # the fake, never the network


def test_search_finds_image_and_audio_models(catalog):
    audio = provider.search_catalog(modality="audio")[0]
    assert [h["id"] for h in audio] == ["mistralai/voxtral-small"]
    image = {h["id"] for h in provider.search_catalog(modality="image")[0]}
    assert image == {"openai/gpt-6-luna", "qwen/qwen3.7-vl", "black-forest-labs/flux-3"}
    vl = provider.catalog_model("qwen/qwen3.7-vl")
    assert vl == {
        "id": "qwen/qwen3.7-vl", "name": "Qwen: Qwen3.7 VL", "vendor": "qwen",
        "context_length": 262144, "prompt_per_mtok": pytest.approx(0.2),
        "completion_per_mtok": pytest.approx(0.8),
        "input_modalities": ["text", "image", "video"], "output_modalities": ["text"],
    }


def test_search_limit_reports_the_total(catalog):
    hits, total = provider.search_catalog(limit=2)
    assert len(hits) == 2 and total == 6


def test_added_model_stays_in_pickers_when_the_catalog_is_down():
    """The autouse fixture leaves the catalog empty = unreachable: the added id is still offered,
    under its id, so an outage never takes a model away from a column's picker."""
    assert not provider.catalog_reachable()
    out = {m["id"]: m for m in provider.picker_models(["qwen/qwen3.7-vl"])}
    assert out["qwen/qwen3.7-vl"] == {
        "id": "qwen/qwen3.7-vl", "label": "qwen/qwen3.7-vl", "kind": "llm",
        "context_tokens": None, "source": "added",
    }
    assert out["openai/gpt-6-luna"]["source"] == "built_in"


# ── the API ──────────────────────────────────────────────────────────────────
async def test_catalog_endpoint(client, sync_db, catalog):
    h = await _owner(client)
    r = await client.get("/api/models/catalog", params={"q": "qwen"}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reachable"] and body["total"] == 2
    assert {m["id"] for m in body["models"]} == {"qwen/qwen3.7-vl", "qwen/qwen3-32b"}
    r = await client.get("/api/models/catalog", params={"q": "luna"}, headers=h)
    assert r.json()["models"][0]["built_in"] is True
    r = await client.get("/api/models/catalog", params={"modality": "smell"}, headers=h)
    assert r.status_code == 400


async def test_catalog_unreachable_is_said_not_raised(client, sync_db):
    h = await _owner(client)
    r = await client.get("/api/models/catalog", headers=h)
    assert r.status_code == 200 and r.json() == {"reachable": False, "total": 0, "models": []}


async def test_add_list_pick_remove(client, sync_db, catalog):
    h = await _owner(client)
    r = await client.post("/api/project/models", json={"model_id": "qwen/qwen3.7-vl"}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [m["id"] for m in body["models"]] == ["qwen/qwen3.7-vl"]
    assert body["models"][0]["input_modalities"] == ["text", "image", "video"]
    assert body["models"][0]["in_catalog"] is True
    assert body["key_configured"] is False  # allowed without a key; the page says one is needed

    # adding twice is a no-op, not a second row
    r = await client.post("/api/project/models", json={"model_id": "qwen/qwen3.7-vl"}, headers=h)
    assert [m["id"] for m in r.json()["models"]] == ["qwen/qwen3.7-vl"]

    # every picker reads this list: the evaluator columns, audits and scenarios ...
    picks = (await client.get("/api/evaluators/models", headers=h)).json()["models"]
    added = [m for m in picks if m["id"] == "qwen/qwen3.7-vl"]
    assert added == [{"id": "qwen/qwen3.7-vl", "label": "Qwen: Qwen3.7 VL", "kind": "llm",
                      "context_tokens": 262144, "source": "added"}]
    # ... and the assistant's
    assistant = (await client.get("/api/project/assistant-model", headers=h)).json()["models"]
    assert "qwen/qwen3.7-vl" in {m["id"] for m in assistant}

    r = await client.delete("/api/project/models/qwen/qwen3.7-vl", headers=h)
    assert r.status_code == 200 and r.json()["models"] == []
    r = await client.delete("/api/project/models/qwen/qwen3.7-vl", headers=h)
    assert r.status_code == 404
    picks = (await client.get("/api/evaluators/models", headers=h)).json()["models"]
    assert "qwen/qwen3.7-vl" not in {m["id"] for m in picks}


@pytest.mark.parametrize("model_id,status,needle", [
    ("qwen/qwen9-imaginary", 400, "not in OpenRouter's model catalog"),
    ("openai/gpt-6-luna", 409, "already built in"),
    ("black-forest-labs/flux-3", 400, "writes text"),
])
async def test_add_rejects(client, sync_db, catalog, model_id, status, needle):
    h = await _owner(client)
    r = await client.post("/api/project/models", json={"model_id": model_id}, headers=h)
    assert r.status_code == status and needle in r.json()["detail"], r.text
    assert (await client.get("/api/project/models", headers=h)).json()["models"] == []


async def test_add_needs_the_catalog(client, sync_db):
    """An id can't be checked with the catalog down: refuse it rather than store a typo."""
    h = await _owner(client)
    r = await client.post("/api/project/models", json={"model_id": "qwen/qwen3.7-vl"}, headers=h)
    assert r.status_code == 503 and "unreachable" in r.json()["detail"]
