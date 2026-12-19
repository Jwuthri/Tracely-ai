"""Assistant attachments are served from our own origin, so what renders inline is decided by the
bytes, never by the Content-Type the uploader chose. An SVG labelled `image/SVG+XML` or
`image/svg+xml; charset=utf-8` used to slip past a case-sensitive suffix check and run its script
for whoever opened the link."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tracely.api.auth import get_principal
from tracely.api.routers import assistant as mod

_SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class _P:
    project_id = "p1"


@pytest.fixture
def client(monkeypatch):
    store: dict = {}
    monkeypatch.setattr(mod.s3, "put_blob", lambda key, raw, mime: store.__setitem__(key, (raw, mime)))
    monkeypatch.setattr(mod.s3, "get_blob_typed", lambda key: store[key])
    app = FastAPI()
    app.include_router(mod.router)
    app.dependency_overrides[get_principal] = lambda: _P()
    return TestClient(app)


def _roundtrip(client, raw: bytes, ctype: str):
    r = client.post("/api/assistant/upload", files={"file": ("x", raw, ctype)})
    assert r.status_code == 200, r.text
    return client.get(f"/api/assistant/files/{r.json()['id']}")


@pytest.mark.parametrize(
    "ctype",
    ["image/svg+xml", "image/SVG+XML", "image/svg+xml; charset=utf-8", "image/png", "text/html"],
)
def test_script_bearing_bytes_are_never_inline_whatever_the_label(client, ctype):
    g = _roundtrip(client, _SVG, ctype)
    assert g.headers["content-disposition"] == "attachment"
    assert g.headers["content-type"] == "application/octet-stream"
    assert g.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("ctype", ["image/png", "application/octet-stream", "IMAGE/PNG; x=1"])
def test_a_real_image_renders_inline_with_its_sniffed_type(client, ctype):
    g = _roundtrip(client, _PNG, ctype)
    assert g.headers["content-disposition"] == "inline"
    assert g.headers["content-type"] == "image/png"
