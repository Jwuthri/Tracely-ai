"""Check the CLI over real HTTP on loopback, with no running Tracely required."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from tracely_sdk.cli import main


@pytest.fixture
def api(monkeypatch):
    state = SimpleNamespace(mode="", requests=[], span=None, polls=0)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, body):
            self.send_response(status)
            if status == 307:
                self.send_header("Location", "/unexpected")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def do_GET(self):
            state.requests.append((self.path, self.headers.get("Authorization")))
            if self.path == "/health":
                return self.reply(200, {"status": "ok"})
            if state.mode == "redirect":
                return self.reply(307, {})
            if state.mode == "auth":
                return self.reply(401, {"detail": "secret-key"})
            trace_id = self.path.rsplit("/", 1)[-1]
            spans = []
            if state.span:
                state.polls += 1
                if state.mode == "wrong trace":
                    trace_id = "other"
                if state.mode != "delayed" or state.polls > 1:
                    spans.append(
                        {
                            "span_id": "other"
                            if state.mode == "wrong span"
                            else state.span.span_id.hex(),
                            "metadata": {}
                            if state.mode == "untagged"
                            else {"tracely.internal.kind": "ingestion_check"},
                        }
                    )
            self.reply(200, {"trace_id": trace_id, "spans": spans})

        def do_POST(self):
            state.requests.append((self.path, self.headers.get("Authorization")))
            if state.mode == "quota":
                return self.reply(429, {"detail": "secret-key"})
            data = self.rfile.read(int(self.headers["Content-Length"]))
            state.mime = self.headers["Content-Type"]
            state.payload = ExportTraceServiceRequest.FromString(data)
            state.span = state.payload.resource_spans[0].scope_spans[0].spans[0]
            self.reply(200, {})

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        monkeypatch.setenv("TRACELY_API", f"http://127.0.0.1:{server.server_port}/")
        monkeypatch.setenv("TRACELY_KEY", "secret-key")
        monkeypatch.setenv("no_proxy", "127.0.0.1")
        try:
            yield state
        finally:
            server.shutdown()
            thread.join()


def test_round_trip(api, monkeypatch, capsys):
    api.mode = "delayed"
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "secret=sensitive")
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    assert main(["doctor"]) == 0
    assert "Ready to trace" in capsys.readouterr().out
    assert api.mime == "application/x-protobuf"
    assert api.polls == 2
    assert b"sensitive" not in api.payload.SerializeToString()
    assert b"secret-key" not in api.payload.SerializeToString()
    [marker] = api.span.attributes
    assert (marker.key, marker.value.string_value) == ("tracely.internal.kind", "ingestion_check")
    get = (f"/api/traces/{api.span.trace_id.hex()}", "Bearer secret-key")
    assert api.requests == [("/health", None), get, ("/v1/traces", "Bearer secret-key"), get, get]


@pytest.mark.parametrize(
    "mode, hint",
    [
        ("auth", "TRACELY_KEY"),
        ("redirect", "TRACELY_API"),
        ("quota", "quota"),
        ("wrong trace", "unexpected trace"),
        ("wrong span", "accepted but unverified"),
        ("untagged", "accepted but unverified"),
    ],
)
def test_failure(api, mode, hint, capsys):
    api.mode = mode
    assert main(["doctor", "--timeout", "0.35"]) == 2
    out, err = capsys.readouterr()
    assert hint in err and "secret-key" not in out + err
    assert "Ready to trace" not in out
    assert not any(path == "/unexpected" for path, _ in api.requests)
    if mode in ("auth", "redirect"):
        assert api.span is None


@pytest.mark.parametrize(
    "args",
    [
        ["--timeout", "nan"],
        ["--timeout", "0"],
        ["--api", "http://remote.invalid"],
        ["--api", "https://secret-key@host"],
        ["--api", "https://host/v1/traces"],
        ["--api", "https://host", "--key", "tracely_dev_key"],
    ],
)
def test_bad_configuration_does_not_send_credentials(args, api, capsys):
    assert main(["doctor", *args]) == 2
    assert not api.requests
    err = capsys.readouterr().err
    assert "Configuration" in err and "secret-key" not in err
