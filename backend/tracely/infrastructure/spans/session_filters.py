"""Additional predicates on complete conversation rows, before paging or counting."""

from tracely.domain.traces.filters import TraceFilters

# Match domain.evaluation.verdict.trace_grade. Aggregate before joining, so
# additional evaluators can never multiply a thread's turns, cost or tokens.
RANK = """max(CASE verdict WHEN 'FAIL' THEN 4 WHEN 'ERROR' THEN 3
           WHEN 'SKIP' THEN 2 WHEN 'PASS' THEN 1 ELSE 0 END)"""

# Without a decisive conversation verdict every selected turn must pass.
GRADE = """CASE WHEN max(turn_rank)=4 OR max(thread_rank)=4 THEN 'FAIL'
               WHEN max(turn_rank)=3 OR max(thread_rank)=3 THEN 'ERROR'
               WHEN max(turn_rank)=2 OR max(thread_rank)=2 THEN 'UNGRADED'
               WHEN min(turn_rank)=1 OR max(thread_rank)=1 THEN 'PASS'
               ELSE 'UNGRADED' END"""


def refine(filters: TraceFilters | None, params: dict, *, pg: bool) -> tuple[str, str, str]:
    """Turn-level fields, conversation-level aggregates and final conditions.

    Each filter must match somewhere within the selected turns. Never discard
    other spans from those turns, which would corrupt the totals and grades.
    """
    if not filters:
        return "", "", ""
    inner, outer, clauses = [], [], []

    def bind(key, value):
        params[key] = value
        kind = "String" if isinstance(value, str) else "Float64"
        return ":" + key if pg else "{" + key + ":" + kind + "}"

    if filters.grade:
        clauses.append("grade = " + bind("grade_filter", filters.grade))

    def exists(predicate: str, name: str, *, negate: bool = False) -> None:
        if pg:
            condition = (
                "EXISTS (SELECT 1 FROM events e WHERE e.project_id=tr.project_id "
                "AND e.trace_id=tr.trace_id AND " + predicate + ")"
            )
            agg = "bool_or"
        else:
            condition = f"max({predicate})"
            agg = "max"
        inner.append(f", {condition} AS t_{name}")
        outer.append(f", {agg}(t_{name}) AS {name}")
        clauses.append("NOT " + name if negate else name)

    if filters.model:
        exists("model_id = " + bind("model_filter", filters.model), "_model_hit")
    if filters.meta_key:
        key = bind(
            "key_filter", "tracely.metadata." + filters.meta_key.removeprefix("tracely.metadata.")
        )
        pred = f"metadata ? {key}" if pg else f"mapContains(metadata, {key})"
        if filters.meta_value:
            field = f"metadata ->> {key}" if pg else f"metadata[{key}]"
            pred += f" AND {field} = " + bind("value_filter", filters.meta_value)
        exists(pred, "_meta_hit")
    if filters.min_cost_usd is not None or filters.max_cost_usd is not None:
        # A missing price is not zero. Only compare fully priced model calls.
        missing = (
            "(model_id<>'' OR tokens>0) AND cost_details='{}'::jsonb"
            if pg
            else "(model_id!='' OR arraySum(mapValues(usage_details))>0) AND empty(cost_details)"
        )
        exists(missing, "_unpriced", negate=True)
        exists("cost_details<>'{}'::jsonb" if pg else "notEmpty(cost_details)", "_priced")
    for field, expr in [("latency_ms", "max_latency"), ("cost_usd", "cost")]:
        for prefix, op in [("min", ">="), ("max", "<=")]:
            key = f"{prefix}_{field}"
            value = getattr(filters, key)
            if value is not None:
                clauses.append(f"{expr} {op} " + bind(key, value))
    return "".join(inner), "".join(outer), "".join(" AND " + c for c in clauses)


def clean(row: dict) -> None:
    for key in ("_model_hit", "_meta_hit", "_priced", "_unpriced"):
        row.pop(key, None)
