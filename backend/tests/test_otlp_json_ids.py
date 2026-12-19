"""OTLP/JSON ids are hex, and a spec exporter's span must land under its own ids.

The OTLP spec ("JSON Protobuf Encoding") carries `traceId`/`spanId` as case-insensitive hex, not
the base64 of the standard Protobuf JSON mapping. `json_format` base64-decoded them without
complaint: the OTel JS exporter's (or Claude Code's `http/json`) trace landed as a 48-char id,
so it never joined Tracely's `traceparent` turn trace or a protobuf service's spans.
"""

from __future__ import annotations

import base64
import json

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from tracely.otel.parser import (
    OtlpDecodeError,
    decode_request,
    parse_otlp_traces,
    parse_otlp_traces_json,
)

TID = "5b8efff798038103d269b633813fc60c"
SID = "eee19b7ec3c1b174"
PID = "eee19b7ec3c1b173"


def _body(trace_id: str, span_id: str, parent: str = "", links: list | None = None) -> bytes:
    span = {
        "traceId": trace_id, "spanId": span_id, "parentSpanId": parent, "name": "llm", "kind": 1,
        "startTimeUnixNano": "1700000000000000000", "endTimeUnixNano": "1700000001000000000",
        **({"links": links} if links else {}),
    }
    return json.dumps({"resourceSpans": [{"resource": {"attributes": []}, "scopeSpans": [
        {"scope": {"name": "s"}, "spans": [span]},
    ]}]}).encode()


def test_spec_hex_ids_keep_their_value():
    ev = parse_otlp_traces_json(_body(TID, SID, PID), "p1")[0]
    assert (ev["trace_id"], ev["span_id"], ev["parent_span_id"]) == (TID, SID, PID)


def test_hex_is_case_insensitive():
    ev = parse_otlp_traces_json(_body(TID.upper(), SID.upper()), "p1")[0]
    assert (ev["trace_id"], ev["span_id"]) == (TID, SID)


def test_a_json_span_and_a_protobuf_span_of_one_trace_share_its_id():
    req = ExportTraceServiceRequest()
    span = req.resource_spans.add().scope_spans.add().spans.add()
    span.trace_id, span.span_id, span.name = bytes.fromhex(TID), bytes.fromhex(PID), "root"
    proto = parse_otlp_traces(req.SerializeToString(), "p1")[0]
    js = parse_otlp_traces_json(_body(TID, SID, PID), "p1")[0]
    assert js["trace_id"] == proto["trace_id"] and js["parent_span_id"] == proto["span_id"]


def test_link_ids_are_hex_too():
    req = decode_request(_body(TID, SID, links=[{"traceId": TID, "spanId": PID}]), "application/json")
    link = req.resource_spans[0].scope_spans[0].spans[0].links[0]
    assert (link.trace_id.hex(), link.span_id.hex()) == (TID, PID)


def test_base64_ids_are_still_read_as_base64():
    """Tracely's own emitter (`domain/simulation/emit.py`) sends base64: 24 and 12 characters,
    never the 32/16 of hex, so it is never rewritten."""
    b64_tid = base64.b64encode(bytes.fromhex(TID)).decode()
    b64_sid = base64.b64encode(bytes.fromhex(SID)).decode()
    ev = parse_otlp_traces_json(_body(b64_tid, b64_sid), "p1")[0]
    assert (ev["trace_id"], ev["span_id"]) == (TID, SID)


@pytest.mark.parametrize(
    "raw", [b"{not json", b"[]", b'"text"', b'{"resourceSpans": [], "resourceSpans": []}']
)
def test_a_body_that_is_not_an_otlp_object_is_a_decode_error(raw):
    with pytest.raises(OtlpDecodeError):
        decode_request(raw, "application/json")
