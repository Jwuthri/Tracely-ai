"""The documented reasoning step, end to end: SDK span -> backend event.

`tracely.thinking(model=...)` + `set_usage(th, thinking_tokens=...)` is how the README records a
reasoning step. The backend dropped those tokens (a non-LLM span's counts were ignored) and the
step had no model to price it with.
"""

from __future__ import annotations

import pytest
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import tracely_sdk as tracely

parser = pytest.importorskip("tracely.otel.parser")


@pytest.fixture(scope="module")
def exporter() -> InMemorySpanExporter:
    tracely.init(env="ci", instrument=False)
    exp = InMemorySpanExporter()
    tracely._provider.add_span_processor(SimpleSpanProcessor(exp))
    return exp


def test_a_thinking_step_reaches_the_backend_with_its_tokens_and_model(exporter):
    exporter.clear()
    with tracely.thinking(agent="support-agent", model="gemini-2.5-pro") as th:
        tracely.set_usage(th, thinking_tokens=120)
    raw = encode_spans(exporter.get_finished_spans()).SerializePartialToString()
    (ev,) = parser.parse_otlp_traces(raw, "p1")
    assert ev["type"] == "THINKING"
    assert ev["usage_details"] == {"output": 120}
    assert ev["model_id"] == "gemini-2.5-pro"
