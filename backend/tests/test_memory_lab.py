import os
from collections import Counter
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from redis import Redis
from redis.exceptions import ConnectionError

from tracely.api.routers import memory_lab as api
from tracely.services import memory_lab as lab


def test_sqlite_retrieval():
    data = api.Comparison(
        baseline=dict(store="sqlite", policy="legacy"),
        candidate=dict(store="sqlite", policy="scoped"),
    )
    result = api.compare(data)
    assert Counter(r["result"] for r in result["baseline"]) == {
        "Leak": 20,
        "Stale": 25,
        "Deleted": 38,
        "Match": 42,
    }
    assert all(r["result"] == "Match" for r in result["candidate"])
    assert result["baseline"][50]["retrieved"]["account"] == "C05"
    assert result["candidate"][50]["retrieved"]["account"] == "C01"
    assert result["candidate"][75]["retrieved"] is None


def test_adapter_missing_or_truncated():
    rows = lab.study(lambda ops: [None for op in ops if op.action == "read"])
    assert rows[0]["result"] == "Missing"
    with pytest.raises(ValueError):
        lab.study(lambda ops: [])


def test_no_external_destination_or_false_pass(monkeypatch):
    with pytest.raises(ValidationError):
        api.Configuration(store="redis", policy="legacy", url="external")
    cfg = api.Configuration(store="redis", policy="scoped")

    def unavailable():
        raise ConnectionError()

    monkeypatch.setattr(lab, "sync_redis", unavailable)
    with pytest.raises(HTTPException) as exc:
        api.compare(api.Comparison(baseline=cfg, candidate=cfg))
    assert exc.value.status_code == 503


def test_isolated_redis(monkeypatch):
    if not (url := os.environ.get("TRACELY_TEST_REDIS_URL")):
        pytest.skip("scratch Redis unavailable")
    cache = Redis.from_url(url)
    token = uuid4()
    monkeypatch.setattr(lab, "sync_redis", lambda: cache)
    monkeypatch.setattr(lab, "uuid4", lambda: token)
    for policy in ("legacy", "scoped", "household", "sticky"):
        ops = lab.scenario()
        assert lab.redis_store(ops, policy) == lab.sqlite_store(ops, policy)
        assert not cache.exists(f"memory-lab:{token.hex}")
