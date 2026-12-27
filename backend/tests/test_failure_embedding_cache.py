"""The embedding cache is per workspace: trace ids are client-chosen, so two workspaces can send
the same one. Keyed by trace alone, the second reused the first's vector (or `merge` re-homed the
first's row). FailureEmbedding's pgvector column won't build on SQLite, so the session here is a
fake that resolves rows by the model's real primary key."""

from __future__ import annotations

from sqlalchemy import inspect

from tracely.infrastructure.db.models import FailureEmbedding
from tracely.services.failure_intel_service import FailureIntelService

_PK = [c.key for c in inspect(FailureEmbedding).primary_key]


class _Session:
    def __init__(self):
        self.rows: dict[tuple, FailureEmbedding] = {}

    def get(self, model, ident):
        assert model is FailureEmbedding
        key = tuple(ident[k] for k in _PK) if isinstance(ident, dict) else tuple(
            ident if isinstance(ident, tuple) else (ident,)
        )
        return self.rows.get(key)

    def merge(self, obj):
        self.rows[tuple(getattr(obj, k) for k in _PK)] = obj

    def commit(self):
        pass


class _Embedder:
    def __init__(self, vec):
        self.vec, self.calls = vec, 0

    def embed(self, texts):
        self.calls += 1
        return [self.vec for _ in texts]


def _embed(session, project_id, vec):
    svc = FailureIntelService(trace_reader=object(), embedder=_Embedder(vec), cluster_engine=object())
    out = svc._embed_with_cache(
        session, project_id, "agent", [("t1", "", "")], {"t1": "summary"}, {"t1": "text"}
    )
    return out, svc.embedder.calls


def test_the_cache_is_keyed_by_project_and_trace():
    assert set(_PK) == {"project_id", "trace_id"}


def test_two_workspaces_with_the_same_trace_id_keep_their_own_vectors():
    s = _Session()
    a, _ = _embed(s, "proj-a", [1.0, 0.0])
    b, b_calls = _embed(s, "proj-b", [0.0, 1.0])
    assert a["t1"] == [1.0, 0.0]
    assert b["t1"] == [0.0, 1.0] and b_calls == 1  # embedded, not borrowed from proj-a
    assert {k[_PK.index("project_id")] for k in s.rows} == {"proj-a", "proj-b"}
    again, calls = _embed(s, "proj-a", [9.9, 9.9])
    assert again["t1"] == [1.0, 0.0] and calls == 0  # still a cache within one workspace
