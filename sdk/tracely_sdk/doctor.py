"""End-to-end ingestion check from the developer's machine, without changing global tracing."""

from __future__ import annotations

import http.client
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.trace import SpanContext, TraceFlags

_MARKER = "tracely.internal.kind"
_KIND = "ingestion_check"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward a workspace credential or probe to another address.


def _probe() -> tuple[str, str, bytes]:
    # Use the installed SDK's OTLP encoder with an isolated resource. No env-derived
    # host/user attributes, ambient parent, sampling or attribute limits on the marker.
    trace = uuid.uuid4().bytes
    sid = uuid.uuid4().bytes[:8]
    now = time.time_ns()
    ctx = SpanContext(
        int.from_bytes(trace, "big"), int.from_bytes(sid, "big"), False, TraceFlags(1)
    )
    span = ReadableSpan(
        name="Tracely ingestion check",
        context=ctx,
        resource=Resource({"service.name": "tracely"}),
        instrumentation_scope=InstrumentationScope("tracely.ingestion_check"),
        attributes={_MARKER: _KIND},
        start_time=now,
        end_time=now,
    )
    return trace.hex(), sid.hex(), encode_spans([span]).SerializeToString()


def _fail(stage: str, hint: str) -> int:
    # Never log an exception, URL, headers or body. Proxies can echo credentials.
    print(f"✗ {stage}: {hint}", file=sys.stderr)
    return 2


def run(api: str, key: str, timeout: float, *, dev_key: str) -> int:
    if not math.isfinite(timeout) or timeout <= 0:
        return _fail("Configuration", "use a positive, finite --timeout in seconds.")
    api = api.rstrip("/")
    try:
        url = urllib.parse.urlsplit(api)
        if (
            url.scheme not in ("https", "http")
            or not url.hostname
            or url.username is not None
            or url.port == 0
            or url.query
            or url.fragment
            or url.path.endswith("/v1/traces")
        ):
            raise ValueError
    except ValueError:
        return _fail("Configuration", "set TRACELY_API to the API base URL without /v1/traces.")
    local = url.hostname in ("localhost", "127.0.0.1", "::1")
    if not local and url.scheme != "https":
        return _fail("Configuration", "use HTTPS for TRACELY_API outside localhost.")
    if not key or (key == dev_key and not local) or not key.isascii() or not key.isprintable():
        return _fail("Configuration", "set TRACELY_KEY to the ingest key from Settings → API keys.")

    deadline = time.monotonic() + timeout
    opener = urllib.request.build_opener(_NoRedirect())

    def request(path: str, *, auth: bool = True, data: bytes | None = None) -> dict:
        req = urllib.request.Request(api + path, data=data)
        if auth:
            req.add_unredirected_header("Authorization", f"Bearer {key}")
        if data is not None:
            req.add_header("Content-Type", "application/x-protobuf")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        with opener.open(req, timeout=min(10, remaining)) as res:
            if data is not None:
                return {}
            body = json.loads(res.read(65536))
            if not isinstance(body, dict):
                raise ValueError
            return body

    stage = "API health"
    try:
        if request("/health", auth=False).get("status") != "ok":
            return _fail(stage, "check TRACELY_API and the server's database health.")
        print("✓ API reachable")
        stage = "SDK"
        trace, sid, payload = _probe()
        print("✓ SDK encoded a private OTLP span")
        stage = "Authentication"
        path = f"/api/traces/{trace}"
        # An absent trace has an empty span list. Check the authenticated API and
        # ensure no prior record can be taken as evidence of this delivery.
        before = request(path)
        if before.get("trace_id") != trace or before.get("spans") != []:
            return _fail(stage, "unexpected trace response. Check TRACELY_API and server version.")
        print("✓ Authentication valid")
        stage = "OTLP delivery"
        request("/v1/traces", data=payload)
        print("✓ Test span accepted")
        stage = "Worker and storage"
        while time.monotonic() < deadline:
            detail = request(path)
            spans = detail.get("spans")
            if detail.get("trace_id") != trace or not isinstance(spans, list):
                return _fail(stage, "unexpected trace response. Check the API and proxy cache.")
            if any(
                isinstance(span, dict)
                and span.get("span_id") == sid
                and isinstance(span.get("metadata"), dict)
                and span["metadata"].get(_MARKER) == _KIND
                for span in spans
            ):
                print("✓ Worker processed the span and storage readback matched. Ready to trace.")
                return 0
            time.sleep(max(0, min(0.75, deadline - time.monotonic())))
        raise TimeoutError
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        if code in (401, 403):
            hint = "check TRACELY_KEY in Settings → API keys."
        elif code == 429:
            hint = "check project quota and rate limits, then retry."
        elif 300 <= code < 400 or code == 404:
            hint = "set TRACELY_API to the direct API base URL, without /v1/traces."
        elif code >= 500:
            hint = "inspect the API and its backing services, then retry."
        else:
            hint = "check the API base URL and OTLP proxy configuration."
        return _fail(stage, f"HTTP {code}. {hint}")
    except TimeoutError:
        if stage == "Worker and storage":
            return _fail(stage, "accepted but unverified. Check /health/queue or raise --timeout.")
        return _fail(stage, "timed out. Check connectivity or raise --timeout.")
    except (OSError, http.client.HTTPException):
        return _fail(stage, "check the API address, DNS, TLS certificates and proxy.")
    except (ValueError, TypeError, RecursionError):
        return _fail(stage, "unexpected response. Check the API base URL and SDK version.")
