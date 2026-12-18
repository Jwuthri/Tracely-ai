"""The Gemini drop-in's token usage: thoughts are output, priced at the output rate.

Gemini reports a thinking model's `thoughts_token_count` BESIDE `candidates_token_count`. The
drop-in sent candidates as `output_tokens` and thoughts only as the `reasoning_tokens` breakdown,
which nothing prices — a 900-thought answer cost as 10 output tokens.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import tracely_sdk as tracely

google = pytest.importorskip("tracely_sdk.google")


@pytest.fixture(scope="module")
def exporter() -> InMemorySpanExporter:
    tracely.init(env="ci", instrument=False)
    exp = InMemorySpanExporter()
    tracely._provider.add_span_processor(SimpleSpanProcessor(exp))
    return exp


def _usage_attrs(exporter: InMemorySpanExporter, **usage) -> dict:
    exporter.clear()
    part = SimpleNamespace(text="hi", function_call=None)
    resp = SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]), finish_reason="STOP")],
        usage_metadata=SimpleNamespace(
            prompt_token_count=100, cached_content_token_count=None, **usage
        ),
    )
    with tracely.llm("gemini-2.5-pro") as span:
        google._capture(span, resp)
    attrs = dict(exporter.get_finished_spans()[-1].attributes or {})
    return {k: v for k, v in attrs.items() if k.startswith("gen_ai.usage.")}


def test_thoughts_are_part_of_the_output_total(exporter):
    attrs = _usage_attrs(exporter, candidates_token_count=10, thoughts_token_count=900)
    assert attrs["gen_ai.usage.output_tokens"] == 910
    assert attrs["gen_ai.usage.reasoning_tokens"] == 900  # still the breakdown


def test_a_model_that_does_not_think_is_unchanged(exporter):
    attrs = _usage_attrs(exporter, candidates_token_count=10, thoughts_token_count=None)
    assert attrs["gen_ai.usage.output_tokens"] == 10
    assert "gen_ai.usage.reasoning_tokens" not in attrs


def test_no_output_counts_sends_no_output(exporter):
    attrs = _usage_attrs(exporter, candidates_token_count=None, thoughts_token_count=None)
    assert "gen_ai.usage.output_tokens" not in attrs
