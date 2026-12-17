"""`conversation_scores_by_thread` exists in both span stores with one shape. CONVERSATION-level scores are
stored on the thread with no trace id, so the gate reads them by thread; the two stores must
answer that read identically (CLAUDE.md: a new read is added to both)."""

from __future__ import annotations

from tracely.infrastructure.clickhouse import trace_reader as ch
from tracely.infrastructure.spans import trace_reader as pg

_ROWS = [("c1", "goal", "FAIL", 0.0, "missed"), ("c1", "tone", "PASS", 1.0, "")]
_WANT = {"c1": [
    {"name": "goal", "verdict": "FAIL", "value": 0.0, "comment": "missed"},
    {"name": "tone", "verdict": "PASS", "value": 1.0, "comment": ""},
]}


def test_clickhouse_reads_conversation_rows_by_thread():
    seen = {}

    class _Res:
        result_rows = _ROWS

    class _Client:
        def query(self, sql, parameters):
            seen.update(sql=sql, params=parameters)
            return _Res()

    got = ch.TraceReader(client=_Client()).conversation_scores_by_thread("p", ["c1", "", "c1"])
    assert got == _WANT
    assert "evaluation_level = 'CONVERSATION'" in seen["sql"] and "session_id IN" in seen["sql"]
    assert seen["params"] == {"p": "p", "t": ["c1"]}


def test_postgres_reads_conversation_rows_by_thread(monkeypatch):
    seen = {}

    def _rows(sql, params):
        seen.update(sql=sql, params=params)
        return _ROWS

    monkeypatch.setattr(pg._pg, "query_rows", _rows)
    got = pg.TraceReader().conversation_scores_by_thread("p", ["c1"])
    assert got == _WANT
    assert "evaluation_level = 'CONVERSATION'" in seen["sql"] and "session_id = ANY" in seen["sql"]


def test_no_threads_reads_nothing():
    assert ch.TraceReader(client=object()).conversation_scores_by_thread("p", []) == {}
    assert pg.TraceReader().conversation_scores_by_thread("p", [""]) == {}
