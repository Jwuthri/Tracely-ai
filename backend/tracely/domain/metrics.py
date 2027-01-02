"""The metrics query behind dashboards: what may be measured, grouped and filtered.

Everything a caller can name is a `Literal` here. Nothing in a request ever becomes SQL: the span
store maps these names to expressions it owns and binds every value (`spans/metrics.py`).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

Grain = Literal["trace", "span", "call", "score"]
Measure = Literal[
    "traces", "failure_rate", "error_rate", "latency", "spans", "span_latency",
    "tokens", "input_tokens", "output_tokens", "cost", "score", "evaluator_fail_rate",
]
Aggregation = Literal["count", "rate", "sum", "avg", "min", "max", "p50", "p95", "p99"]
DimensionName = Literal[
    "agent", "environment", "version", "user", "metadata", "model", "tool", "span_name", "evaluator",
]
Bucket = Literal["none", "auto", "hour", "day", "week"]

_SPREAD = ("p50", "p95", "p99", "avg", "min", "max")
# measure -> (what one sample is, its unit, allowed aggregations; the first is the default)
MEASURES: dict[str, tuple[Grain, str, tuple[str, ...]]] = {
    "traces": ("trace", "count", ("count",)),
    "failure_rate": ("trace", "ratio", ("rate",)),
    "error_rate": ("trace", "ratio", ("rate",)),
    "latency": ("trace", "ms", _SPREAD),
    "spans": ("span", "count", ("count",)),
    "span_latency": ("span", "ms", _SPREAD),
    "tokens": ("call", "tokens", ("sum", *_SPREAD)),
    "input_tokens": ("call", "tokens", ("sum", *_SPREAD)),
    "output_tokens": ("call", "tokens", ("sum", *_SPREAD)),
    "cost": ("call", "usd", ("sum", *_SPREAD)),
    "score": ("score", "score", ("avg", "p50", "p95", "p99", "min", "max")),
    "evaluator_fail_rate": ("score", "ratio", ("rate",)),
}
# A trace has one of each of these. It can have many of the span dimensions, so a trace (or a
# grade of one) counts in every group it touched and the groups can add up to more than the total.
SPAN_DIMENSIONS = ("model", "tool", "span_name")

MAX_DAYS = 90
MAX_HOURLY = timedelta(days=14)
MAX_SERIES = 20  # groups on a time chart; without a bucket, up to 50


def _text(value: str) -> str:
    # Postgres text cannot hold NUL, and a lone surrogate cannot be encoded: a 422, never a 500.
    if "\x00" in value or any("\ud800" <= c <= "\udfff" for c in value):
        raise ValueError("unsupported character")
    return value


Value = Annotated[str, Field(max_length=256), AfterValidator(_text)]
Key = Annotated[str, Field(min_length=1, max_length=128), AfterValidator(_text)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Dimension(_Strict):
    dimension: DimensionName
    key: Key | None = Field(default=None, description="The metadata key. Only for `metadata`.")

    @model_validator(mode="after")
    def _key_is_for_metadata(self):
        if (self.dimension == "metadata") != (self.key is not None):
            raise ValueError("Supply key with the metadata dimension, and only there.")
        return self


class Filter(Dimension):
    op: Literal["is", "is_not", "contains"] = "is"
    values: list[Value] = Field(
        min_length=1, max_length=20,
        description='Matches any of these. An empty string means "not recorded".',
    )

    @model_validator(mode="after")
    def _contains_something(self):
        if self.op == "contains" and self.dimension in ("agent", "version"):
            raise ValueError("Name the agents or versions to match.")
        if self.op == "contains" and not all(self.values):
            raise ValueError("Enter the text to search for.")
        return self


class MetricQuery(_Strict):
    measure: Measure
    aggregation: Aggregation | None = Field(
        default=None, description="Defaults to the measure's usual one: count, rate, p50 or sum."
    )
    bucket: Bucket = "none"
    filters: list[Filter] = Field(default_factory=list, max_length=10)
    group_by: list[Dimension] = Field(default_factory=list, max_length=2)
    limit: int = Field(default=10, ge=1, le=50, description='Groups to return. The rest become "Other".')

    @model_validator(mode="after")
    def _combination(self):
        grain, _, allowed = MEASURES[self.measure]
        self.aggregation = self.aggregation or allowed[0]  # type: ignore[assignment]
        if self.aggregation not in allowed:
            raise ValueError(f"{self.measure} supports these aggregations: {', '.join(allowed)}.")
        if len({g.dimension for g in self.group_by}) != len(self.group_by):
            raise ValueError("Group by two different dimensions.")
        if grain != "score" and any(
            d.dimension == "evaluator" for d in (*self.filters, *self.group_by)
        ):
            raise ValueError("The evaluator dimension needs score or evaluator_fail_rate.")
        if self.bucket != "none" and self.group_by and self.limit > MAX_SERIES:
            raise ValueError(f"A time chart can show up to {MAX_SERIES} groups.")
        return self

    @property
    def grain(self) -> Grain:
        return MEASURES[self.measure][0]

    @property
    def unit(self) -> str:
        return MEASURES[self.measure][1]

    @property
    def overlapping(self) -> bool:
        """One sample can land in several groups."""
        return self.grain in ("trace", "score") and any(
            g.dimension in SPAN_DIMENSIONS for g in self.group_by
        )


def resolve_bucket(bucket: str, start: datetime, end: datetime) -> str:
    if bucket == "auto":
        return "hour" if end - start <= timedelta(days=2) else "day"
    if bucket == "hour" and end - start > MAX_HOURLY:
        raise ValueError(f"Hourly charts cover up to {MAX_HOURLY.days} days.")
    return bucket


def timeline(bucket: str, start: datetime, end: datetime) -> list[datetime]:
    """Every UTC bucket that touches `[start, end)`. Weeks start on Monday."""
    at = start.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    if bucket != "hour":
        at = at.replace(hour=0)
    if bucket == "week":
        at -= timedelta(days=at.weekday())
    step = bucket_length(bucket)
    out = []
    while at < end:
        out.append(at)
        at += step
    return out


def bucket_length(bucket: str) -> timedelta:
    return {"hour": timedelta(hours=1), "day": timedelta(days=1), "week": timedelta(weeks=1)}[bucket]


# ── dashboards ────────────────────────────────────────────────────────────────


class Chart(_Strict):
    id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=36)
    title: Value = Field(min_length=1, max_length=100)
    type: Literal["line", "bar", "number", "table"]
    wide: bool = False
    query: MetricQuery

    @model_validator(mode="after")
    def _type_fits_query(self):
        q = self.query
        timed = q.bucket != "none"
        if self.type == "line" and not timed:
            raise ValueError("A line chart needs a time bucket.")
        if self.type in ("number", "table") and timed:
            raise ValueError(f"A {self.type} covers the whole range. Remove the time bucket.")
        if self.type == "number" and q.group_by:
            raise ValueError("A single number cannot be grouped.")
        if self.type == "table" and not q.group_by:
            raise ValueError("A table needs something to group by.")
        if self.type == "bar":
            if not timed and not q.group_by:
                raise ValueError("A bar chart needs a time bucket or something to group by.")
            if timed and q.group_by and (q.aggregation not in ("count", "sum") or q.overlapping):
                raise ValueError("These groups do not add up, so bars cannot stack. Use a line chart.")
        return self


class DashboardConfig(_Strict):
    days: Literal[7, 14, 30, 90] = 14
    filters: list[Filter] = Field(default_factory=list, max_length=5)
    charts: list[Chart] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def _shared_rules(self):
        if any(f.dimension == "evaluator" for f in self.filters):
            raise ValueError("Filter by evaluator on a chart. Most measures have no evaluator.")
        if any(len(self.filters) + len(c.query.filters) > 10 for c in self.charts):
            raise ValueError("Use up to 10 filters per chart, including the dashboard's.")
        if len({c.id for c in self.charts}) != len(self.charts):
            raise ValueError("Chart ids must be unique.")
        return self


def _chart(id: str, title: str, type: str, wide: bool = False, **query) -> dict:
    return {"id": id, "title": title, "type": type, "wide": wide, "query": query}


# Served from code, so every workspace has it from its first page view and nobody can delete it.
STARTER_ID = "starter"
STARTER = DashboardConfig.model_validate({
    "charts": [
        _chart("traces", "Traces", "number", measure="traces"),
        _chart("failures", "Failure rate", "number", measure="failure_rate"),
        _chart("p95", "p95 latency", "number", measure="latency", aggregation="p95"),
        _chart("cost", "Application cost", "number", measure="cost"),
        _chart("failures-agent", "Failure rate by agent", "line", measure="failure_rate",
               bucket="auto", group_by=[{"dimension": "agent"}], limit=5),
        _chart("cost-model", "Cost by model", "bar", measure="cost", bucket="auto",
               group_by=[{"dimension": "model"}], limit=5),
        _chart("evaluators", "Fail rate by evaluator", "bar", measure="evaluator_fail_rate",
               group_by=[{"dimension": "evaluator"}], limit=8),
        _chart("tools", "p95 latency by tool", "bar", measure="span_latency", aggregation="p95",
               filters=[{"dimension": "tool", "op": "is_not", "values": [""]}],
               group_by=[{"dimension": "tool"}], limit=8),
    ],
})
