"""Where a span's `env` comes from: the axis production alerts, gates and evaluators filter on."""

from __future__ import annotations

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from tracely.domain.evaluation.targeting import spec_applies
from tracely.otel import events_from_request
from tracely.otel.parser import has_live_spans


def _request(resource: dict | None = None, span: dict | None = None) -> ExportTraceServiceRequest:
    req = ExportTraceServiceRequest()
    rs = req.resource_spans.add()
    sp = rs.scope_spans.add().spans.add(name="s", trace_id=b"\x01" * 16, span_id=b"\x02" * 8)
    for target, attrs in ((rs.resource, resource), (sp, span)):
        for key, value in (attrs or {}).items():
            target.attributes.add(key=key).value.string_value = value
    return req


def _envs(resource: dict | None = None, span: dict | None = None) -> tuple[str, str]:
    event = events_from_request(_request(resource, span), "p")[0]
    return event["env"], event["environment"]


NEW, OLD, LANGFUSE = (
    "deployment.environment.name", "deployment.environment", "langfuse.environment",
)


@pytest.mark.parametrize("key", [NEW, OLD, LANGFUSE])
def test_each_standard_attribute_works_on_the_resource_and_on_the_span(key):
    assert _envs(resource={key: "staging"}) == ("staging", "staging")
    assert _envs(span={key: "staging"}) == ("staging", "staging")


def test_nothing_set_is_prod():
    assert _envs() == ("prod", "default")


def test_precedence():
    attrs = {LANGFUSE: "d", OLD: "c", NEW: "b", "tracely.env": "a"}
    assert _envs(resource=attrs) == ("a", "b")
    del attrs["tracely.env"]
    assert _envs(resource=attrs) == ("b", "b")
    del attrs[NEW]
    assert _envs(resource=attrs) == ("c", "c")


def test_the_span_wins_for_one_attribute_but_the_attribute_order_comes_first():
    assert _envs(resource={OLD: "staging"}, span={OLD: "dev"}) == ("dev", "dev")
    assert _envs(resource={"tracely.env": "staging"}, span={NEW: "dev"}) == ("staging", "dev")
    # An empty span attribute says nothing, so it does not hide the resource's.
    assert _envs(resource={NEW: "staging"}, span={NEW: " "}) == ("staging", "staging")


@pytest.mark.parametrize("key", ["tracely.env", NEW, OLD, LANGFUSE])
@pytest.mark.parametrize("value", ["prod", "production", "Production", " PROD "])
def test_production_spellings_become_prod(key, value):
    assert _envs(resource={key: value})[0] == "prod"


def test_other_names_are_kept():
    assert _envs(resource={NEW: " Staging "})[0] == "staging"  # readiness matches it exactly
    assert _envs(resource={NEW: "qa-eu"})[0] == "qa-eu"
    # Evaluators already target the exact name an SDK user chose.
    assert _envs(span={"tracely.env": "QA-EU"})[0] == "QA-EU"


def test_default_means_not_set():
    assert _envs(resource={LANGFUSE: "default"}) == ("prod", "default")
    assert _envs(resource={NEW: "default", OLD: "staging"}) == ("staging", "staging")


@pytest.mark.parametrize("value", ["ci", "CI", "demo", "sample"])
def test_only_tracely_env_can_claim_a_reserved_name(value):
    """`ci` makes a trace a gate candidate; `demo` and `sample` hide it as seeded data."""
    for key in (NEW, OLD, LANGFUSE):
        assert _envs(resource={key: value}) == (f"otel:{value.lower()}", value)
        assert has_live_spans(_request(resource={key: value}))
    assert _envs(resource={"tracely.env": value.lower()})[0] == value.lower()


def test_an_evaluator_targeting_production_still_matches():
    spec = {"score_name": "s", "target_env": "production"}
    ctx = {"agent_id": "", "agent_slug": "", "trace_id": "t"}
    assert spec_applies(spec, env="prod", **ctx)
    assert spec_applies({**spec, "target_env": "prod"}, env="production", **ctx)
    assert not spec_applies(spec, env="staging", **ctx)
