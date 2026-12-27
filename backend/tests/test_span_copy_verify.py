"""The copy verifier's comparison (`same`): which ClickHouse-vs-Postgres differences it reports.

The verifier decides whether `SPAN_STORE` may be switched, so a count that differs must be
reported, daily counts included. Pure: no store is touched.
"""

from __future__ import annotations

from typing import Any

import pytest

from tracely.infrastructure.spans.copy import same


def _day(date: str, traces: int, failures: int = 0) -> dict[str, Any]:
    return {"date": date, "traces": traces, "failures": failures}


CASES: list[tuple[str, Any, Any, str, list[str]]] = [
    ("daily equal", [_day("d1", 400)], [_day("d1", 400)], "daily_trace_failures", []),
    (
        "daily off by 1%",
        [_day("d1", 400)],
        [_day("d1", 396)],
        "daily_trace_failures",
        ["daily_trace_failures[0].traces: 400 vs 396"],
    ),
    (
        "daily off by one",
        [_day("d1", 2)],
        [_day("d1", 1)],
        "daily_trace_failures",
        ["daily_trace_failures[0].traces: 2 vs 1"],
    ),
    (
        "daily failures off by one",
        [_day("d1", 400, 10)],
        [_day("d1", 400, 9)],
        "daily_trace_failures",
        ["daily_trace_failures[0].failures: 10 vs 9"],
    ),
    (
        "differences that cancel across days",
        [_day("d1", 400), _day("d2", 300)],
        [_day("d1", 397), _day("d2", 303)],
        "daily_trace_failures",
        [
            "daily_trace_failures[0].traces: 400 vs 397",
            "daily_trace_failures[1].traces: 300 vs 303",
        ],
    ),
    (
        "ops daily traces",
        {"daily": [{"traces": 400, "tokens": 9000}]},
        {"daily": [{"traces": 396, "tokens": 9000}]},
        "ops_metrics",
        ["ops_metrics.daily[0].traces: 400 vs 396"],
    ),
    (
        "ops daily percentile within one",
        {"daily": [{"p95": 101}]},
        {"daily": [{"p95": 100}]},
        "ops_metrics",
        [],
    ),
    (
        "window total",
        (400, 10),
        (396, 10),
        "trace_failure_totals",
        ["trace_failure_totals[0]: 400 vs 396"],
    ),
    ("int vs equal float", {"cost": 3}, {"cost": 3.0}, "ops_metrics", []),
]


@pytest.mark.parametrize(
    ("clickhouse", "postgres", "path", "expected"),
    [case[1:] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_same_reports_count_differences(
    clickhouse: Any, postgres: Any, path: str, expected: list[str]
) -> None:
    assert same(clickhouse, postgres, path) == expected
