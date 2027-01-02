"""The OTLP edge acknowledges only what the worker can parse. A 200 tells the exporter the batch
is safe and it will never resend it, so a body that is still gzip-compressed (the OTel
Collector's `otlphttp` default) or is not OTLP at all must be inflated or refused here, not
dropped by the worker after six retries."""

from __future__ import annotations

import gzip
from datetime import UTC, datetime

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

import tracely.api.routers.otlp as otlp_router
from tracely.config import settings
from tracely.otel import parse_otlp_traces


def _req() -> bytes:
    req = ExportTraceServiceRequest()
    span = req.resource_spans.add().scope_spans.add().spans.add()
    span.trace_id = bytes(range(16))
    span.span_id = bytes(range(8))
    span.name = "root"
    span.start_time_unix_nano = 1
    span.end_time_unix_nano = 2
    return req.SerializeToString()


@pytest.fixture
async def key(make_workspace):
    _, _, k = await make_workspace("ws", "tk_key", "o@x.test")
    return k.key


@pytest.fixture
def captured(monkeypatch):
    got: list[tuple] = []
    monkeypatch.setattr(otlp_router, "ingest_otlp", lambda pid, ct, raw, live: got.append((ct, raw)))
    return got


def _h(key, ct="application/x-protobuf", **extra):
    return {"Authorization": f"Bearer {key}", "Content-Type": ct, **extra}


async def test_gzip_body_is_stored_inflated_so_the_worker_can_parse_it(client, key, captured):
    r = await client.post(
        "/v1/traces", content=gzip.compress(_req()), headers=_h(key, **{"Content-Encoding": "gzip"})
    )
    assert r.status_code == 200, r.text
    [(_, stored)] = captured
    assert stored == _req()
    assert len(parse_otlp_traces(stored, "p")) == 1


async def test_every_member_of_a_multi_member_gzip_body_is_kept(client, key, captured):
    half = len(_req()) // 2
    body = gzip.compress(_req()[:half]) + gzip.compress(_req()[half:])
    r = await client.post("/v1/traces", content=body, headers=_h(key, **{"Content-Encoding": "gzip"}))
    assert r.status_code == 200, r.text
    assert captured == [("application/x-protobuf", _req())]


async def test_trailing_zero_padding_after_the_gzip_stream_is_accepted(client, key, captured):
    body = gzip.compress(_req()) + b"\x00" * 64
    r = await client.post("/v1/traces", content=body, headers=_h(key, **{"Content-Encoding": "gzip"}))
    assert r.status_code == 200, r.text
    assert captured == [("application/x-protobuf", _req())]


async def test_a_flood_of_gzip_members_is_refused_quickly(client, key, captured):
    """Each member makes the inflater copy the rest of the input, so a body of 100k empty
    members (2 MB) used to cost seconds of CPU per request."""
    import time

    body = gzip.compress(b"") * 100_000
    t0 = time.monotonic()
    r = await client.post("/v1/traces", content=body, headers=_h(key, **{"Content-Encoding": "gzip"}))
    assert r.status_code == 400 and "members" in r.json()["detail"]
    assert time.monotonic() - t0 < 1.0
    assert captured == []


async def test_json_ignores_unknown_fields_and_content_type_case(client, key, captured):
    """OTLP receivers ignore fields they do not know: a newer exporter must not get a 400."""
    body = b'{"resourceSpans": [], "someFutureField": 1}'
    r = await client.post("/v1/traces", content=body, headers=_h(key, "Application/JSON"))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/json" and r.json() == {}
    assert captured == [("Application/JSON", body)]


async def test_gzip_json_body_is_inflated_too(client, key, captured):
    body = b'{"resourceSpans": []}'
    r = await client.post(
        "/v1/traces",
        content=gzip.compress(body),
        headers=_h(key, "application/json", **{"Content-Encoding": "GZIP"}),
    )
    assert r.status_code == 200, r.text
    assert captured == [("application/json", body)]


@pytest.mark.parametrize(
    ("ct", "body", "encoding"),
    [
        ("application/json", b"{not json", None),
        ("application/x-protobuf", b"\xff\xff\xff\xff", None),
        ("application/x-protobuf", b"\x1f\x8b not really gzip", "gzip"),
        ("application/x-protobuf", gzip.compress(_req())[:-6], "gzip"),  # truncated stream
    ],
)
async def test_an_unparseable_body_is_refused_not_acknowledged(
    client, key, captured, ct, body, encoding
):
    headers = _h(key, ct, **({"Content-Encoding": encoding} if encoding else {}))
    r = await client.post("/v1/traces", content=body, headers=headers)
    assert r.status_code == 400, r.text
    assert captured == []


async def test_an_unsupported_encoding_is_415(client, key, captured):
    r = await client.post("/v1/traces", content=_req(), headers=_h(key, **{"Content-Encoding": "br"}))
    assert r.status_code == 415
    assert captured == []


async def test_the_size_limit_applies_to_the_inflated_body(client, key, captured, monkeypatch):
    monkeypatch.setattr(settings, "max_ingest_bytes", 1024)
    bomb = gzip.compress(b"\x00" * 10_000)  # ~40 bytes on the wire
    assert len(bomb) < 1024
    r = await client.post("/v1/traces", content=bomb, headers=_h(key, **{"Content-Encoding": "gzip"}))
    assert r.status_code == 413
    assert captured == []


async def test_identity_encoding_passes_through(client, key, captured):
    r = await client.post(
        "/v1/traces", content=_req(), headers=_h(key, **{"Content-Encoding": "identity"})
    )
    assert r.status_code == 200
    assert captured == [("application/x-protobuf", _req())]


async def test_a_live_audits_spans_are_not_stamped_as_accepted_production(client, key, monkeypatch):
    accepted = []
    monkeypatch.setattr(otlp_router, "ingest_otlp", lambda pid, ct, raw, live: accepted.append(live))
    seen = {(bytes(range(16)).hex(), datetime.fromtimestamp(1 / 1e9, tz=UTC))}
    for audited in (set(), seen):
        monkeypatch.setattr(otlp_router.audit_traffic, "in_request", lambda pid, req, a=audited: a)
        assert (await client.post("/v1/traces", content=_req(), headers=_h(key))).status_code == 200
    assert accepted == [True, False]


def test_live_acceptance_ignores_samples_probes_and_empty_batches():
    from tracely.otel.parser import has_live_spans

    req = ExportTraceServiceRequest()
    assert not has_live_spans(req)
    resource = req.resource_spans.add()
    scope = resource.scope_spans.add()
    one = scope.spans.add(trace_id=b"a" * 16, span_id=b"1" * 8)
    assert has_live_spans(req)
    scope.scope.name = "tracely.simulation"
    assert not has_live_spans(req)
    scope.scope.name = ""
    resource.resource.attributes.add(key="tracely.env").value.string_value = "demo"
    assert not has_live_spans(req)
    resource.resource.ClearField("attributes")
    second = scope.spans.add(trace_id=one.trace_id, span_id=b"2" * 8)
    second.attributes.add(key="tracely.sample").value.bool_value = True
    assert not has_live_spans(req)
    probe = scope.spans.add(trace_id=b"b" * 16, span_id=b"3" * 8)
    probe.attributes.add(key="tracely.internal.kind").value.string_value = "ingestion_check"
    assert not has_live_spans(req)
    scope.spans.add(trace_id=b"c" * 16, span_id=b"4" * 8)
    assert has_live_spans(req)
