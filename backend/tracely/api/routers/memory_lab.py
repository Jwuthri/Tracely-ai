"""Compare retrieval policies without exposing external connections or real customer data."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from redis.exceptions import RedisError

from tracely.api.auth import require_role
from tracely.auth import Principal
from tracely.services.memory_lab import Policy, redis_store, sqlite_store, study

router = APIRouter(prefix="/api/memory-lab")


class Configuration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    store: Literal["sqlite", "redis"]
    policy: Policy


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid")
    baseline: Configuration
    candidate: Configuration


@router.post("")
def compare(body: Comparison, caller: Principal = Depends(require_role("OWNER", "ADMIN"))):
    def run(config):
        adapter = redis_store if config.store == "redis" else sqlite_store
        return study(lambda ops: adapter(ops, config.policy))

    try:
        return dict(baseline=run(body.baseline), candidate=run(body.candidate))
    except RedisError:
        raise HTTPException(503, "Redis unavailable. No comparison was scored.") from None
