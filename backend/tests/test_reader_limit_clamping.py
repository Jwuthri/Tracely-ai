"""All ClickHouse and Postgres span/trace list readers clamp negative limits to 0."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from tracely.infrastructure.clickhouse import async_reader as ch_async
from tracely.infrastructure.clickhouse.trace_reader import TraceReader as ChTraceReader
from tracely.infrastructure.spans import reads as pg_async
from tracely.infrastructure.spans.trace_reader import TraceReader as PgTraceReader


@pytest.mark.parametrize(("limit", "expected"), [(-5, 0), (0, 0), (12, 12)])
async def test_search_threads_clamps_limit_in_both_stores(monkeypatch, limit, expected):
    ch_client = MagicMock()
    ch_client.query = AsyncMock(return_value=MagicMock(result_rows=[]))
    monkeypatch.setattr(ch_async, "get_async_client", AsyncMock(return_value=ch_client))

    pg_calls: list[dict] = []

    async def fake_pg_rows(sql, params=None):
        pg_calls.append(params or {})
        return []

    monkeypatch.setattr(pg_async, "aquery_rows", fake_pg_rows)

    await ch_async.search_threads("proj", "hello", limit=limit)
    await pg_async.search_threads("proj", "hello", limit=limit)

    assert ch_client.query.call_args.kwargs["parameters"]["n"] == expected
    assert pg_calls[0]["n"] == expected


@pytest.mark.parametrize(("limit", "expected"), [(-5, 0), (0, 0), (12, 12)])
async def test_list_readers_clamp_limit_in_both_stores(monkeypatch, limit, expected):
    ch_client = MagicMock()
    ch_client.query = AsyncMock(return_value=MagicMock(column_names=[], result_rows=[]))
    monkeypatch.setattr(ch_async, "get_async_client", AsyncMock(return_value=ch_client))

    pg_calls: list[dict] = []

    async def fake_pg(sql, params=None):
        pg_calls.append(params or {})
        return []

    monkeypatch.setattr(pg_async, "aquery", fake_pg)
    monkeypatch.setattr(pg_async, "aquery_rows", fake_pg)

    await ch_async.traces_overview("proj", limit)
    assert ch_client.query.call_args_list[0].kwargs["parameters"]["n"] == expected
    ch_client.query.reset_mock()
    await pg_async.traces_overview("proj", limit)
    assert pg_calls[-1]["n"] == expected

    ch_client.query.reset_mock()
    pg_calls.clear()
    await ch_async.evaluator_score_queue("proj", "judge", limit=limit, offset=-4)
    ch_params = ch_client.query.call_args.kwargs["parameters"]
    assert (ch_params["lim"], ch_params["off"]) == (expected, 0)
    ch_client.query.reset_mock()
    await pg_async.evaluator_score_queue("proj", "judge", limit=limit, offset=-4)
    assert (pg_calls[-1]["lim"], pg_calls[-1]["off"]) == (expected, 0)

    ch_client.query.reset_mock()
    pg_calls.clear()
    await ch_async.sessions_overview("proj", limit, offset=-4)
    ch_params = ch_client.query.call_args_list[0].kwargs["parameters"]
    assert (ch_params["n"], ch_params["o"]) == (expected, 0)
    ch_client.query.reset_mock()
    await pg_async.sessions_overview("proj", limit, offset=-4)
    assert (pg_calls[-1]["n"], pg_calls[-1]["o"]) == (expected, 0)


@pytest.mark.parametrize(("limit", "expected"), [(-1, 0), (0, 0), (15, 15)])
def test_trace_reader_clamps_limit_in_both_stores(monkeypatch, limit, expected):
    ch_client = MagicMock()
    ch_client.query.return_value = MagicMock(result_rows=[])
    ch_reader = ChTraceReader(ch_client)

    pg_calls: list[dict] = []

    def fake_pg_rows(sql, params=None):
        pg_calls.append(params or {})
        return []

    monkeypatch.setattr("tracely.infrastructure.spans.trace_reader._pg.query_rows", fake_pg_rows)
    pg_reader = PgTraceReader()

    for reader in (ch_reader, pg_reader):
        reader.latest_traces_for_env("proj", "agent", "prod", limit=limit)
        reader.traces_with_input("proj", "agent", "hi", limit=limit)
        reader.traces_for_run("proj", "agent", "run-1", limit=limit)
        reader.failing_trace_reasons("proj", limit=limit)
        reader.recent_failing_traces("proj", limit=limit)

    ch_limits = [c.kwargs["parameters"]["n"] for c in ch_client.query.call_args_list]
    pg_limits = [p["n"] for p in pg_calls]
    assert ch_limits == [expected] * 5
    assert pg_limits == [expected] * 5
