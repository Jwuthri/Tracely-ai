"""Structured conversation search parameters, shared by both stores."""

from typing import Literal

from pydantic import BaseModel, Field


class TraceFilters(BaseModel):
    grade: Literal["PASS", "FAIL", "ERROR", "UNGRADED"] | None = None
    model: str = Field(default="", max_length=256)
    meta_key: str = Field(default="", max_length=128)
    meta_value: str = Field(default="", max_length=512)
    min_latency_ms: float | None = Field(default=None, ge=0, le=1e12)
    max_latency_ms: float | None = Field(default=None, ge=0, le=1e12)
    min_cost_usd: float | None = Field(default=None, ge=0, le=1e12)
    max_cost_usd: float | None = Field(default=None, ge=0, le=1e12)
