"""A late batch re-arms the debounce of the thread its trace is graded under.

`evaluate_run_task` schedules the whole-thread pass on `conv:<thread>`, and a trace with no
conversation id is its own thread (thread_id = trace_id). A later batch for that trace bumped only
the conversation ids it carried, so `conv:<trace_id>` was never bumped: the pass graded the partial
trace and its sequential columns recorded it done for good.
"""

from __future__ import annotations

import pytest

from tracely.services.ingestion_service import IngestionService
from tracely.workers import tasks


def _ingest(monkeypatch, events: list[dict]) -> list[str]:
    bumped: list[str] = []
    monkeypatch.setattr(tasks.eval_debounce, "bump", lambda p, k: bumped.append(k) or len(bumped))
    monkeypatch.setattr(tasks.evaluate_run_task, "apply_async", lambda *a, **k: None)
    monkeypatch.setattr(tasks.quota_service, "record_ingested_traces", lambda *a, **k: None)
    mod = "tracely.services.ingestion_service"
    monkeypatch.setattr(f"{mod}.blobstore.get_blob", lambda key: b"")
    monkeypatch.setattr(f"{mod}.decode_request", lambda raw, ct: None)
    monkeypatch.setattr(f"{mod}.events_from_request", lambda req, pid: [dict(e) for e in events])
    monkeypatch.setattr(f"{mod}.spans.insert_events", lambda evs: None)
    for name in ("_attribute_default_agent", "_attach_costs", "_resolve_registry_ids",
                 "_extract_agent_definitions", "_fill_agents_workflow_root",
                 "_milestone_first_trace"):
        monkeypatch.setattr(IngestionService, name, staticmethod(lambda *a, **k: None))
    tasks.ingest_otlp_blob.run("p1", "k", "application/x-protobuf")
    return bumped


def _ev(span: str, conversation: str = "", internal: str = "") -> dict:
    return {"trace_id": "T", "span_id": span, "conversation_id": conversation,
            "internal_kind": internal}


def test_a_trace_without_a_conversation_bumps_its_own_thread(monkeypatch):
    assert _ingest(monkeypatch, [_ev("b")]) == ["T", "conv:T"]


@pytest.mark.parametrize(
    "events", [[_ev("a", "C")], [_ev("a", "C"), _ev("b")]], ids=["every-span", "some-spans"]
)
def test_a_conversation_trace_bumps_its_conversation_and_its_trace(monkeypatch, events):
    assert sorted(_ingest(monkeypatch, events)) == ["T", "conv:C", "conv:T"]


def test_a_recording_bumps_nothing(monkeypatch):
    assert _ingest(monkeypatch, [_ev("r", "C", internal="eval")]) == []
