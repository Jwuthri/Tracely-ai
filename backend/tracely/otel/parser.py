"""Top-level OTLP entry points: protobuf + JSON parsers + the request → events orchestrator."""

from __future__ import annotations

import base64
import json
from collections.abc import Set
from datetime import datetime
from typing import Any

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)

from tracely.otel.attributes import _attrs, _ns_to_dt
from tracely.otel.span_mapper import _map_span
from tracely.otel.tool_enrichment import _enrich_tool_io


def has_live_spans(
    req: ExportTraceServiceRequest, audited: Set[tuple[str, datetime]] = frozenset()
) -> bool:
    """Check only routing tags at the edge. Leave expensive span mapping to the worker.

    Match the first-trace milestone: one sample tag marks its entire trace, even when
    an untagged span arrives first. A separate live trace in the batch still counts.
    `audited` are the spans a live audit caused (`services/audit_traffic`), filed as internal.
    """
    keys = {"tracely.internal.kind", "tracely.sample", "tracely.env"}
    candidates: set[bytes] = set()
    samples: set[bytes] = set()
    for rs in req.resource_spans:
        resource = _attrs([kv for kv in rs.resource.attributes if kv.key in keys])
        for ss in rs.scope_spans:
            for span in ss.spans:
                if not span.trace_id or not span.span_id:
                    continue
                tags = resource | _attrs([kv for kv in span.attributes if kv.key in keys])
                if tags.get("tracely.internal.kind"):
                    continue
                if audited and (span.trace_id.hex(), _ns_to_dt(span.start_time_unix_nano)) in audited:
                    continue
                if (
                    ss.scope.name == "tracely.simulation"
                    or tags.get("tracely.env") in ("demo", "sample")
                    or str(tags.get("tracely.sample", "")).lower() in ("true", "1")
                ):
                    samples.add(span.trace_id)
                else:
                    candidates.add(span.trace_id)
    return bool(candidates - samples)


def events_from_request(
    req: ExportTraceServiceRequest, project_id: str
) -> list[dict[str, Any]]:
    """Walk every resource span, scope span, and span in the request → list of event dicts."""
    events: list[dict[str, Any]] = []
    for rs in req.resource_spans:
        resource_attrs = _attrs(list(rs.resource.attributes))
        for ss in rs.scope_spans:
            scope_name = ss.scope.name if ss.scope else ""
            scope_version = ss.scope.version if ss.scope else ""
            # OTLP schema_url = the semantic-convention version (D4). Prefer scope-level (the
            # instrumentor's semconv), fall back to the resource's.
            schema_url = ss.schema_url or rs.schema_url
            for span in ss.spans:
                events.append(_map_span(
                    resource_attrs, scope_name, scope_version, span, project_id, schema_url,
                ))
    _enrich_tool_io(events)
    return events


# OTLP/JSON carries span and trace ids as case-insensitive HEX (OTLP spec, "JSON Protobuf
# Encoding": not the base64 of the standard Protobuf JSON mapping), on `Span` and `Link` alike.
# `json_format` decodes `bytes` as base64 and never raises on hex, so a spec id became a 24-byte
# (trace) or 12-byte (span) id nothing could join: not Tracely's `traceparent` turn trace, not a
# protobuf service's spans of the same trace. Base64 of a well-sized id is 24 or 12 characters,
# never 32 or 16, so pure hex of exactly the spec length is unambiguous — Tracely's own emitter
# (`domain/simulation/emit.py`, base64) is untouched.
_HEX_ID_LENGTHS = {
    "traceId": 32, "trace_id": 32,
    "spanId": 16, "span_id": 16,
    "parentSpanId": 16, "parent_span_id": 16,
}
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


def _hex_ids_to_base64(obj: dict) -> None:
    for key, length in _HEX_ID_LENGTHS.items():
        value = obj.get(key)
        if isinstance(value, str) and len(value) == length and _HEX_DIGITS.issuperset(value):
            obj[key] = base64.b64encode(bytes.fromhex(value)).decode()


def _normalize_json_ids(body: Any) -> None:
    """Rewrite every spec-length hex id of every span and link in an OTLP/JSON body to the
    base64 `json_format` expects, in place."""
    if not isinstance(body, dict):
        return
    for rs in _items(body, "resourceSpans", "resource_spans"):
        for ss in _items(rs, "scopeSpans", "scope_spans"):
            for span in _items(ss, "spans"):
                _hex_ids_to_base64(span)
                for link in _items(span, "links"):
                    _hex_ids_to_base64(link)


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict:
    """`json_format.Parse` refuses an object with a repeated key; `json.loads` keeps the last.
    Kept refused, so which of two values counts is never decided silently."""
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise OtlpDecodeError(f"duplicate key {key!r} in the OTLP/JSON body")
        out[key] = value
    return out


def _items(obj: Any, *keys: str) -> list[dict]:
    if not isinstance(obj, dict):
        return []
    for key in keys:
        value = obj.get(key)
        if isinstance(value, list):
            return [v for v in value if isinstance(v, dict)]
    return []


class OtlpDecodeError(ValueError):
    """The body is not an OTLP ExportTraceServiceRequest in the encoding its Content-Type names."""


def decode_request(raw: bytes, content_type: str) -> ExportTraceServiceRequest:
    """Decode an (already inflated) OTLP/HTTP body: JSON when the Content-Type says so, else
    protobuf. The one place that rule lives, shared by the edge (which refuses a body it cannot
    decode rather than acknowledging it) and the worker (which maps it)."""
    from google.protobuf import json_format
    from google.protobuf.message import DecodeError

    req = ExportTraceServiceRequest()
    try:
        if "json" in (content_type or "").lower():
            body = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicate_keys)
            if not isinstance(body, dict):
                raise OtlpDecodeError("an OTLP/JSON body is a JSON object")
            _normalize_json_ids(body)
            # OTLP receivers must ignore fields they do not know (a newer exporter's additions).
            json_format.ParseDict(body, req, ignore_unknown_fields=True)
        else:
            req.ParseFromString(raw)
    except (DecodeError, json_format.ParseError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise OtlpDecodeError(str(e) or type(e).__name__) from e
    return req


def parse_otlp_traces(raw: bytes, project_id: str) -> list[dict[str, Any]]:
    """Parse an OTLP/protobuf ExportTraceServiceRequest into Tracely event dicts."""
    return events_from_request(decode_request(raw, "application/x-protobuf"), project_id)


def parse_otlp_traces_json(raw: bytes, project_id: str) -> list[dict[str, Any]]:
    """Parse OTLP/JSON into Tracely event dicts."""
    return events_from_request(decode_request(raw, "application/json"), project_id)
