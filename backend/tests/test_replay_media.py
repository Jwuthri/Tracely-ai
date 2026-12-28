import hashlib
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tracely.api.routers import audits
from tracely.domain.audit.config import Environment
from tracely.services import replay_media
from tracely.services.sandbox_session import SandboxSession

MP4 = b"\x00\x00\x00\x18ftypisom" + bytes(12) + b"moovmdat"


def test_requires_explicit_desktop_recording():
    assert not Environment(mode="sandbox", packs=["computer"]).record_desktop
    for mode, packs in [("synthetic", ["computer"]), ("sandbox", ["dev"])]:
        with pytest.raises(ValueError, match="Recording requires"):
            Environment(mode=mode, packs=packs, record_desktop=True)


def test_finish_is_idempotent_and_preserves_only_the_reference(monkeypatch):
    puts = []
    monkeypatch.setattr(replay_media.blobstore, "put_blob", lambda *args: puts.append(args))
    session = SandboxSession(None, project_id="alpha", rollout_id="r", record={"capturing": True})
    monkeypatch.setattr(
        session, "_exec", lambda _: SimpleNamespace(exit_code=0, output=b"1730000000000\n" + MP4)
    )
    session.finish_recording()
    session.finish_recording()
    asset = hashlib.sha256(MP4).hexdigest()
    assert session.record == {"recordings": [{"asset": asset, "start_ms": 1730000000000}]}
    assert puts == [
        (replay_media.blobstore.audit_blob_key("alpha", "recordings/" + asset), MP4, "video/mp4")
    ]


def test_failed_capture_does_not_prevent_disposal(monkeypatch):
    removed = []
    session = SandboxSession(
        SimpleNamespace(destroy=removed.append),
        project_id="p",
        rollout_id="r",
        record={"capturing": True, "ref": "box"},
    )
    monkeypatch.setattr(
        session, "_exec", lambda _: SimpleNamespace(exit_code=0, output=b"1730000000000\ninvalid")
    )
    session.destroy()
    assert removed == ["box"]
    assert session.record == {"capture_failed": True}


def test_video_api_rejects_invalid_media_and_streams_a_scoped_range(monkeypatch):
    app = FastAPI()
    app.include_router(audits.router)
    app.dependency_overrides[audits.get_project_id] = lambda: "alpha"
    client = TestClient(app)
    assert client.get("/api/replay-media/invalid").status_code == 404
    url = "/api/replay-media/" + "b" * 64
    assert client.get(url, headers={"range": "bytes=1-4,7-9"}).status_code == 416
    assert (
        client.post(
            "/api/replay-media", content=b"html", headers={"content-type": "video/mp4"}
        ).status_code
        == 422
    )
    monkeypatch.setattr(replay_media, "MAX_BYTES", 10)
    assert (
        client.post(
            "/api/replay-media", content=MP4, headers={"content-type": "video/mp4"}
        ).status_code
        == 413
    )
    closed = []

    def read(project, asset, byte_range):
        assert (project, asset, byte_range) == ("alpha", "b" * 64, "bytes=4-7")
        return {
            "Body": SimpleNamespace(
                iter_chunks=lambda **kw: iter([MP4[4:8]]), close=lambda: closed.append(1)
            ),
            "ContentLength": 4,
            "ContentRange": "bytes 4-7/32",
        }

    monkeypatch.setattr(audits.blobstore, "open_recording", read)
    response = client.get(url, headers={"range": "bytes=4-7"})
    assert response.status_code == 206
    assert response.content == b"ftyp" and closed
    assert response.headers["content-range"] == "bytes 4-7/32"
