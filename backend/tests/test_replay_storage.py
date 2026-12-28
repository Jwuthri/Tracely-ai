from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from tracely.api.routers.admin import ReplayRetention
from tracely.infrastructure.blob import s3
from tracely.services import replay_frames as frames
from tracely.services import replay_storage as storage


def test_storage_and_expiry(monkeypatch):
    now = datetime.now(UTC)
    old = now - timedelta(days=40)
    db = MagicMock()
    db.__enter__.return_value = db
    db.scalar.return_value = 30
    db.get.return_value = SimpleNamespace(replay_retention_days=30)
    monkeypatch.setattr(storage, "SyncSessionLocal", lambda: db)
    clips = {"recordings": [{"asset": "shared"}]}
    rows = [
        ("a", "DONE", old, clips, "audit", "Audit", "run"),
        ("b", "DONE", now, dict(**clips, rejudge_of_rollout="a"), "audit", "Audit", "run2"),
        ("c", "DONE", old, {}, "audit", "Audit", "run"),
        ("d", "JUDGING", None, {}, "audit", "Audit", "run"),
    ]
    monkeypatch.setattr(storage, "references", lambda *_: rows)
    objects = [
        {"path": name, "Size": 10, "LastModified": old}
        for name in (
            "assets/seed",
            "frames/a/one",
            "frames/c/two",
            "frames/d/three",
            "recordings/shared",
            "recordings/unused",
        )
    ]
    objects.append({"path": "recordings/new", "Size": 10, "LastModified": now})
    monkeypatch.setattr(s3, "replay_objects", lambda project: objects)
    deleted = []

    def remove(project, obj):
        assert project == "p"
        deleted.append(obj["path"])
        return True

    monkeypatch.setattr(s3, "delete_replay_object", remove)
    report = storage.inventory("p")
    assert report["bytes"] == 70 and report["audits"][0]["bytes"] == 40
    assert len(report["videos"]) == 3
    assert storage.expire("p", 7, now) == 0  # stale task
    assert storage.expire("p", 30, now) == 2
    assert deleted == ["frames/c/two", "recordings/unused"]
    with pytest.raises(ValidationError):
        ReplayRetention(days=1)


def test_frame_replaced_only_when_video_decodes(monkeypatch):
    store = {}
    monkeypatch.setattr(s3, "put_blob", lambda key, body, mime: store.update({key: body}))
    monkeypatch.setattr(s3, "get_blob", store.__getitem__)
    rid = str(uuid4())
    png = b"\x89PNG\r\n\x1a\n" + bytes(256)
    ref = frames.store("p", rid, png, "screenshot.png")
    other = frames.store("p", str(uuid4()), png, "screenshot.png")
    clip = "a" * 64
    nodes = [
        {"role": "tool", "name": "computer", "attachments": [ref, other], "ts_ns": 2_000_000_000}
    ]
    store[s3.audit_blob_key("p", "recordings/" + clip)] = b"video"

    def decode(path, offset):
        assert offset == 1500
        return b"derived"

    monkeypatch.setattr(frames, "_png", decode)
    assert frames.read("p", ref["asset"]) == png
    frames.compact("p", rid, nodes, [{"asset": clip, "start_ms": 500}])
    assert frames.read("p", ref["asset"]) == b"derived"
    assert frames.read("p", other["asset"]) == png
    with pytest.raises(KeyError):
        frames.read("other", ref["asset"])


def test_changed_object_survives_cleanup(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(s3, "_s3", lambda: client)
    now = datetime.now(UTC)
    obj = {"Key": s3.audit_blob_key("p", "recordings/abc"), "LastModified": now, "ETag": "old"}
    client.head_object.return_value = {"LastModified": now, "ETag": "new"}
    assert not s3.delete_replay_object("p", obj)
    client.delete_object.assert_not_called()
    with pytest.raises(ValueError):
        s3.delete_replay_object("q", obj)
