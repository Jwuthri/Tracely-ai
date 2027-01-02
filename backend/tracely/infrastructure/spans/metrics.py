"""The dashboards' metrics query, for both span stores.

One builder writes both dialects, so the stores cannot drift in what they count: the skeleton is
shared and only the fragments in `_Postgres` / `_ClickHouse` differ. Callers pass a validated
`MetricQuery`. Names in it select an expression written here, and every value is bound.

Rules shared with Trends:
- a trace belongs to the window its FIRST span started in, and its spans and grades go with it;
- internal runs are excluded (`_REAL`), and a trace fails by the one verdict policy (`_FAILING`).

A conversation's grade has no trace of its own. It is placed at that conversation's latest turn in
the window.

Shape: units (one row per sample, with its groups) -> top groups -> the rest folded into "Other"
-> aggregate. "Other" is computed from the samples, never from the other groups' results: a p95
cannot be averaged, and a trace that used two small models is still one trace.
"""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tracely.domain.metrics import SPAN_DIMENSIONS, Dimension, Filter, MetricQuery
from tracely.infrastructure import spans
from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.spans import _pg, reads

QUERY_TIMEOUT_S = 15
_META = "tracely.metadata."
_GRADED = "verdict NOT IN ('ERROR', 'SKIP', 'NOT_RUN')"
# A client clock can run ahead of ours, so a grade may look a little older than its trace.
_SCORE_SLACK = timedelta(days=1)


# ponytail: per process. A dashboard sends its charts together, and the API's pool has 10 connections.
_SLOTS = asyncio.Semaphore(4)


class MetricsTooSlow(Exception):
    """The query hit its time or memory limit."""


class _Postgres:
    lo, hi, slo = ":lo", ":hi", ":slo"
    events, scores = "events", "scores"
    live = "project_id = :p"
    online, failing = reads._ONLINE, reads._FAILING
    span_ms = reads._SPAN_MS
    tokens, input_tokens, output_tokens = "e.tokens", "e.input_tokens", "e.output_tokens"
    cost, priced = "e.cost", "e.cost_details <> '{}'::jsonb"
    collate = ' COLLATE "C"'
    # Spans are reached through the traces already selected (the primary key's prefix).
    span_scope = "trace_id IN (SELECT trace_id FROM runs)"
    total = "count(*) OVER ()"

    @staticmethod
    def one(name: str) -> str:
        return f"CAST(:{name} AS text)"

    @classmethod
    def among(cls, expr: str, name: str) -> str:
        return f"{expr} = ANY(CAST(:{name} AS text[]))"

    @classmethod
    def pair_among(cls, a: str, b: str, x: str, y: str) -> str:
        return f"({a}, {b}) IN (SELECT * FROM unnest(CAST(:{x} AS text[]), CAST(:{y} AS text[])))"

    @classmethod
    def contains(cls, expr: str, name: str) -> str:
        return f"{expr} ILIKE {cls.one(name)}"

    pattern = staticmethod(_pg.like)

    @staticmethod
    def bucket(name: str) -> str:
        return f"date_trunc('{name}', ts AT TIME ZONE 'UTC')"

    @staticmethod
    def agg(fn: str) -> str:
        if fn[0] == "p":
            return (f"percentile_cont(0.{fn[1:]}) WITHIN GROUP (ORDER BY val) "
                    "FILTER (WHERE priced = 1)::float8")
        return f"{fn}(val) FILTER (WHERE priced = 1)::float8"

    @classmethod
    def runs(cls, dims: set[str], keys: dict[str, str]) -> str:
        cols = ["t.trace_id", "t.thread_id AS thread", "t.ts_min AS ts", "t.latency_ms AS ms",
                "t.has_error AS err", "t.agent_id AS d_agent", "t.env AS d_environment"]
        cols += [f"coalesce(t.metadata->>{cls.one(k)}, '') AS {col}" for col, k in keys.items()]
        extra = ""
        if dims & {"user", "version"}:
            cols += ["x.d_user", "x.d_version"]
            own = "e.agent_id = t.agent_id AND e.agent_version_id <> ''"
            extra = (
                " CROSS JOIN LATERAL (SELECT max(e.user_id) AS d_user, "
                f"CASE WHEN count(DISTINCT e.agent_version_id) FILTER (WHERE {own}) = 1 "
                f"THEN min(e.agent_version_id) FILTER (WHERE {own}) ELSE '' END AS d_version "
                "FROM events e WHERE e.project_id = t.project_id AND e.trace_id = t.trace_id) x"
            )
        return (f"SELECT {', '.join(cols)} FROM traces t{extra} WHERE t.project_id = :p "
                f"AND t.{reads._REAL} AND t.ts_min >= :lo AND t.ts_min < :hi")


class _ClickHouse:
    _time = "fromUnixTimestamp64Milli({{{}:Int64}})".format
    lo, hi, slo = _time("lo"), _time("hi"), _time("slo")
    events, scores = "events FINAL", "scores FINAL"
    live = "project_id = {p:String} AND is_deleted = 0"
    online, failing = ch._ONLINE, ch._FAILING
    span_ms = ch._MS
    tokens = "toInt64(arraySum(mapValues(e.usage_details)))"
    input_tokens, output_tokens = "toInt64(e.usage_details['input'])", "toInt64(e.usage_details['output'])"
    cost, priced = "toFloat64(arraySum(mapValues(e.cost_details)))", "notEmpty(e.cost_details)"
    collate = ""
    span_scope = f"{ch._REAL}{ch._window_prune(lo, hi)}"
    total = "count() OVER ()"

    @staticmethod
    def one(name: str) -> str:
        return "{" + name + ":String}"

    @staticmethod
    def among(expr: str, name: str) -> str:
        return "has({" + name + ":Array(String)}, " + expr + ")"

    @staticmethod
    def pair_among(a: str, b: str, x: str, y: str) -> str:
        return "has(arrayZip({" + x + ":Array(String)}, {" + y + ":Array(String)}), (" + f"{a}, {b}))"

    @classmethod
    def contains(cls, expr: str, name: str) -> str:
        return f"positionCaseInsensitiveUTF8({expr}, {cls.one(name)}) > 0"

    @staticmethod
    def pattern(value: str) -> str:
        return value

    @staticmethod
    def bucket(name: str) -> str:
        return f"toDateTime(dateTrunc('{name}', ts, 'UTC'), 'UTC')"

    @staticmethod
    def agg(fn: str) -> str:
        if fn[0] == "p":
            return f"quantileExactInclusiveIf(0.{fn[1:]})(val, priced = 1)"
        return f"toFloat64({fn}OrNullIf(val, priced = 1))"

    @classmethod
    def runs(cls, dims: set[str], keys: dict[str, str]) -> str:
        cols = [
            "trace_id",
            "if(max(conversation_id) != '', max(conversation_id), trace_id) AS thread",
            "min(start_time) AS ts",
            "dateDiff('millisecond', min(start_time), max(coalesce(end_time, start_time))) AS ms",
            "countIf(level = 'ERROR') > 0 AS err",
            f"{ch._TRACE_AGENT} AS d_agent",
            "max(env) AS d_environment",
        ]
        if "user" in dims:
            cols.append("max(user_id) AS d_user")
        if "version" in dims:
            own = ("arrayFilter(x -> x.1 = d_agent, "
                   "groupUniqArrayIf((agent_id, agent_version_id), agent_version_id != ''))")
            cols.append(f"if(length({own}) = 1, ({own}[1]).2, '') AS d_version")
        cols += [f"argMaxIf(metadata[{cls.one(k)}], start_time, mapContains(metadata, {cls.one(k)})) AS {col}"
                 for col, k in keys.items()]
        window = ch._started_in(cls.lo, cls.hi)
        return (f"SELECT {', '.join(cols)} FROM events FINAL WHERE {cls.live} AND {ch._REAL}"
                f"{window} GROUP BY trace_id")


_SPAN_EXPR = {
    "model": "model_id",
    "span_name": "name",
    "tool": "CASE WHEN type = 'TOOL' THEN name ELSE '' END",
}


class _Builder:
    """Turns one query into SQL. `params` collects every caller-supplied value."""

    def __init__(self, q: MetricQuery, bucket: str) -> None:
        self.q, self.bucket = q, bucket
        self.d = _Postgres if spans.POSTGRES else _ClickHouse
        self.params: dict[str, Any] = {}
        self.keys: dict[str, str] = {}  # metadata column -> the parameter that holds its key
        self.names = {x.dimension for x in (*q.filters, *q.group_by)}
        self.filters = [(f, self._column(f)) for f in q.filters]
        self.groups = [(g, self._column(g)) for g in q.group_by]

    def _column(self, x: Dimension) -> str:
        if x.dimension != "metadata":
            return f"d_{x.dimension}"
        n = len(self.keys)
        self.params[f"k{n}"] = _META + (x.key or "")
        self.keys[f"d_meta{n}"] = f"k{n}"
        return f"d_meta{n}"

    def _bind(self, value: Any) -> str:
        name = f"v{len(self.params)}"
        self.params[name] = value
        return name

    def _matches(self, expr: str, f: Filter) -> str:
        if f.op == "contains":
            return "(" + " OR ".join(
                self.d.contains(expr, self._bind(self.d.pattern(v))) for v in f.values
            ) + ")"
        return self.d.among(expr, self._bind(list(f.values)))

    def _span_values(self, dimension: str, where: str = "") -> str:
        """`trace_id, v` for every span of the selected traces that has the dimension."""
        expr = _SPAN_EXPR[dimension]
        d = self.d
        return (f"SELECT trace_id, v FROM (SELECT trace_id, {expr} AS v FROM {d.events} "
                f"WHERE {d.live} AND {d.span_scope}) sv WHERE v <> ''{where}")

    def _filter(self, f: Filter, column: str) -> str:
        if f.dimension not in SPAN_DIMENSIONS:
            expr = self._matches(column, f)
        else:
            # The trace's set of values, not one span's: "is not X" means no span used X.
            hit = self._span_values(f.dimension, " AND " + self._matches("v", f))
            expr = f"trace_id IN (SELECT trace_id FROM ({hit}) hit)"
            if f.op != "contains" and "" in f.values:
                some = self._span_values(f.dimension)
                expr = f"({expr} OR trace_id NOT IN (SELECT trace_id FROM ({some}) anyv))"
        return f"NOT ({expr})" if f.op == "is_not" else expr

    def units(self, grouped: bool) -> tuple[str, str]:
        """`(WITH …, SELECT …)`: one row per sample, with `id, ts, val, hit, priced[, g0, g1]`."""
        q, d, grain = self.q, self.d, self.q.grain
        spanwise = grain in ("span", "call")
        own, rest = [], []
        for f, column in self.filters:
            if f.dimension == "evaluator" or (spanwise and f.dimension in SPAN_DIMENSIONS):
                expr = self._matches("s.name" if f.dimension == "evaluator" else f"e.d_{f.dimension}", f)
                own.append(f"NOT ({expr})" if f.op == "is_not" else expr)
            else:
                rest.append(self._filter(f, column))
        ctes = [f"runs AS ({d.runs(self.names, self.keys)})",
                "t AS (SELECT * FROM runs" + (f" WHERE {' AND '.join(rest)}" if rest else "") + ")"]

        joins, groups = "", []
        for i, (g, column) in enumerate(self.groups if grouped else []):
            if g.dimension == "evaluator":
                expr = "s.name"
            elif g.dimension not in SPAN_DIMENSIONS:
                expr = f"t.{column}"
            elif spanwise:
                expr = f"e.d_{g.dimension}"
            else:
                joins += (f" LEFT JOIN (SELECT DISTINCT trace_id, v FROM ({self._span_values(g.dimension)}) "
                          f"sg{i}) j{i} ON j{i}.trace_id = t.trace_id")
                expr = f"coalesce(j{i}.v, '')"
            groups.append(f"{expr} AS g{i}")

        val, hit, priced = "0", "0", "1"
        if grain == "trace":
            unit_id, source = "t.trace_id", "t"
            if q.measure == "latency":
                val = "t.ms"
            elif q.measure == "error_rate":
                hit = "CASE WHEN t.err THEN 1 ELSE 0 END"
            elif q.measure == "failure_rate":
                hit = f"CASE WHEN t.trace_id IN ({d.failing}) THEN 1 ELSE 0 END"
        elif spanwise:
            unit_id = "''"
            named = ", ".join(f"{expr} AS d_{name}" for name, expr in _SPAN_EXPR.items())
            source = (f"(SELECT trace_id, {named}, model_id, usage_details, cost_details, "
                      + ("tokens, input_tokens, output_tokens, cost, " if spans.POSTGRES else "")
                      + f"{d.span_ms} AS span_ms FROM {d.events} WHERE {d.live} AND {d.span_scope}) e "
                      "INNER JOIN t ON t.trace_id = e.trace_id")
            if q.measure == "span_latency":
                val = "e.span_ms"
            elif grain == "call":
                # The calls the Costs report counts.
                own.append(f"(e.model_id <> '' OR {d.tokens} > 0 OR {d.priced})")
                val = getattr(d, q.measure)
                if q.measure == "cost":
                    priced = f"CASE WHEN {d.priced} THEN 1 ELSE 0 END"
        else:
            unit_id, source = "s.id", "s INNER JOIN t ON t.trace_id = s.tid"
            base = f"{d.live} AND {d.online} AND {_GRADED} AND created_at >= {d.slo}"
            cols = "id, name, value, verdict"
            ctes += [
                # Plain aggregation by thread: the latest turn, ties broken by id.
                "latest AS (SELECT thread, trace_id AS tid FROM (SELECT thread, trace_id, "
                "row_number() OVER (PARTITION BY thread ORDER BY ts DESC, trace_id DESC) AS nth "
                "FROM runs) turns WHERE nth = 1)",
                f"s AS (SELECT {cols}, coalesce(trace_id, '') AS tid FROM {d.scores} "
                f"WHERE {base} AND evaluation_level <> 'CONVERSATION' UNION ALL "
                f"SELECT {cols}, latest.tid AS tid FROM (SELECT {cols}, coalesce(session_id, '') AS sid "
                f"FROM {d.scores} WHERE {base} AND evaluation_level = 'CONVERSATION') c "
                "INNER JOIN latest ON latest.thread = c.sid)",
            ]
            if q.measure == "score":
                own.append("s.value IS NOT NULL")
                val = "s.value"
            else:
                own.append("s.verdict IN ('PASS', 'FAIL')")
                hit = "CASE WHEN s.verdict = 'FAIL' THEN 1 ELSE 0 END"
        cols = [f"{unit_id} AS id", "t.ts AS ts", f"{val} AS val", f"{hit} AS hit",
                f"{priced} AS priced", *groups]
        where = f" WHERE {' AND '.join(own)}" if own else ""
        return "WITH " + ", ".join(ctes), f"SELECT {', '.join(cols)} FROM {source}{joins}{where}"

    def _measures(self) -> str:
        fn = self.q.aggregation or ""
        # count and rate come from the sample counts, so they need no aggregate of their own.
        value = "NULL" if fn in ("count", "rate") else self.d.agg(fn)
        return f"count(*) AS samples, sum(hit) AS hits, sum(1 - priced) AS unpriced, {value} AS value"

    def total(self) -> str:
        head, units = self.units(grouped=False)
        return f"{head} SELECT {self._measures()} FROM ({units}) u"

    def top(self) -> str:
        """The groups to show. Counts and sums rank by value. A rate or percentile ranks by
        samples: by value, one slow trace would push every busy group into "Other"."""
        head, units = self.units(grouped=True)
        gs = ", ".join(f"g{i}" for i in range(len(self.groups)))
        ties = ", ".join(f"g{i}{self.d.collate}" for i in range(len(self.groups)))
        rank = "value DESC NULLS LAST, samples DESC" if self.q.aggregation == "sum" else "samples DESC"
        self.params["lim"] = self.q.limit
        limit = ":lim" if spans.POSTGRES else "{lim:UInt32}"
        return (f"{head} SELECT * FROM (SELECT {gs}, {self._measures()}, {self.d.total} AS groups "
                f"FROM ({units}) u GROUP BY {gs}) r ORDER BY {rank}, {ties} LIMIT {limit}")

    def series(self, shown: list[tuple[str, ...]]) -> str:
        """Per bucket and per shown group, plus each group's own whole-window row (`whole = 1`)."""
        head, units = self.units(grouped=bool(self.groups))
        keys: list[str] = []
        if self.groups:
            n = len(self.groups)
            for i in range(n):
                self.params[f"t{i}"] = [s[i] for s in shown]
            top = (self.d.among("g0", "t0") if n == 1 else self.d.pair_among("g0", "g1", "t0", "t1"))
            folded = ", ".join(f"CASE WHEN {top} THEN g{i} ELSE '' END AS f{i}" for i in range(n))
            keys = ["other", *(f"f{i}" for i in range(n))]
            units = (f"SELECT {'DISTINCT ' if self.q.overlapping else ''}id, ts, val, hit, priced, "
                     f"CASE WHEN {top} THEN 0 ELSE 1 END AS other, {folded} FROM ({units}) x")
        if self.bucket == "none":
            by, whole, b = ", ".join(keys), "1", "NULL"
        else:
            by = f"GROUPING SETS (({', '.join(['b', *keys])}), ({', '.join(keys)}))"
            whole, b = "grouping(b)", "b"
            units = f"SELECT *, {self.d.bucket(self.bucket)} AS b FROM ({units}) y"
        cols = "".join(k + ", " for k in keys)
        return (f"{head} SELECT {cols}{b} AS at, {whole} AS whole, {self._measures()} "
                f"FROM ({units}) u" + (f" GROUP BY {by}" if by else ""))


async def _run(statement: str, params: dict[str, Any]) -> list[dict]:
    try:
        if spans.POSTGRES:
            async with _pg.ASYNC.connect() as conn:
                await conn.execute(text(f"SET LOCAL statement_timeout = {QUERY_TIMEOUT_S * 1000}"))
                return _pg.dicts((await conn.execute(text(statement), params)).mappings())
        client = await ch.get_async_client()
        result = await client.query(
            statement, parameters=params,
            settings={"max_execution_time": QUERY_TIMEOUT_S, "timeout_overflow_mode": "throw"},
        )
        return [dict(zip(result.column_names, row)) for row in result.result_rows]
    except DBAPIError as e:
        if "57014" in (getattr(e.orig, "sqlstate", None), getattr(e.orig, "pgcode", None)):
            raise MetricsTooSlow from e
        raise
    except Exception as e:
        # clickhouse-connect has one error class. 159 = time limit, 241 = memory limit.
        if any(code in str(e) for code in ("TIMEOUT_EXCEEDED", "MEMORY_LIMIT_EXCEEDED")):
            raise MetricsTooSlow from e
        raise


def _cell(row: dict, q: MetricQuery) -> dict:
    samples, unpriced = int(row["samples"]), int(row["unpriced"] or 0)
    value: float | None
    if q.aggregation == "count":
        value = samples
    elif q.aggregation == "rate":
        value = int(row["hits"] or 0) / samples if samples else None
    else:
        value = None if row["value"] is None or math.isnan(row["value"]) else float(row["value"])
        if value is None and q.aggregation == "sum" and not samples:
            value = 0.0
        if value is not None and q.unit == "ms":
            value = math.floor(value)  # whole milliseconds, as Trends shows them
    cell = {"value": value, "samples": samples}
    if q.measure == "cost":
        cell["unpriced"] = unpriced
    return cell


def _utc(at: date | datetime) -> datetime:
    if not isinstance(at, datetime):
        at = datetime(at.year, at.month, at.day)
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)


async def query(
    project_id: str, q: MetricQuery, window: tuple[datetime, datetime], bucket: str, advisory: list[str]
) -> dict:
    """`{total, groups, series: [{group: (values), other, value, samples, points: {at: cell}}]}`.

    `bucket` is already resolved (`none`, `hour`, `day` or `week`). Buckets with no samples are
    absent from `points`. `groups` is how many exist, shown or not."""
    lo, hi = (w.astimezone(UTC).replace(microsecond=w.microsecond // 1000 * 1000) for w in window)
    times: dict[str, Any] = {"lo": lo, "hi": hi, "slo": lo - _SCORE_SLACK}
    if not spans.POSTGRES:
        times = {k: int(v.timestamp() * 1000) for k, v in times.items()}
    base = {"p": project_id, "adv": list(advisory), **times}

    async def run(build) -> list[dict]:
        builder = _Builder(q, bucket)
        statement = build(builder)
        async with _SLOTS:
            return await _run(statement, {**builder.params, **base})

    empty = {"samples": 0, "hits": 0, "unpriced": 0, "value": None}
    n = len(q.group_by)
    total = None
    shown: list[tuple[str, ...]] = []
    groups = 0
    if n:
        total = _cell((await run(_Builder.total))[0], q)
        top = await run(_Builder.top)
        shown = [tuple(r[f"g{i}"] for i in range(n)) for r in top]
        groups = int(top[0]["groups"]) if top else 0
        if bucket == "none" and groups <= len(shown):
            return {"total": total, "groups": groups, "series": [
                {"group": g, "other": False, **_cell(r, q), "points": {}} for g, r in zip(shown, top)
            ]}
        if not shown:
            return {"total": total, "groups": 0, "series": []}
    series: dict[tuple, dict] = {}
    for r in await run(lambda b: b.series(shown)) or [{**empty, "whole": 1, "at": None}]:
        other = bool(r.get("other"))
        key = ("other",) if other else tuple(r[f"f{i}"] for i in range(n))
        entry = series.setdefault((other, key), {"points": {}})
        if int(r["whole"]):
            entry.update(_cell(r, q))
        else:
            entry["points"][_utc(r["at"])] = _cell(r, q)
    order = [(False, g) for g in shown] if n else [(False, ())]
    rows = [{"group": k[1], "other": k[0], **series[k]} for k in [*order, (True, ("other",))] if k in series]
    return {"total": total or {k: v for k, v in rows[0].items() if k in ("value", "samples", "unpriced")},
            "groups": groups, "series": rows}
