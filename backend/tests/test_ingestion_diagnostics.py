"""Exercise the public OTLP edge and worker. The network adapters stay in memory."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from tracely.api.routers import otlp
from tracely.auth.tokens import issue_session
from tracely.infrastructure.db import models
from tracely.services import ingestion_diagnostics as diagnostics
from tracely.services import ingestion_service as ingest
from tracely.workers import tasks

PATH = "/api/project/ingestion"


class Redis:
    def __init__(self):
        self.values = {}

    async def set(self, key, value, *, ex, nx=False):
        if nx and key in self.values:
            return False
        assert ex == (30 if nx else 86400)
        self.values[key] = value
        return True

    async def mget(self, keys):
        return [self.values.get(key) for key in keys]


@pytest.fixture
async def workspace(monkeypatch, make_workspace, engine, session):
    redis = Redis()
    monkeypatch.setattr(diagnostics, "async_redis", lambda: redis)
    monkeypatch.setattr(diagnostics, "sync_redis", lambda: Mock())
    async with engine.begin() as conn:
        await conn.run_sync(models.Agent.__table__.create)
    project, user, key = await make_workspace("one", "tk_private", "a@x.test")
    other, _, _ = await make_workspace("two", "tk_other", "b@x.test")
    session.add_all(
        [
            models.Agent(project_id=project.id, id="a", slug="assistant"),
            models.Agent(project_id=project.id, id="b", slug="new"),
            models.Agent(project_id=other.id, id="c", slug="foreign"),
        ]
    )
    await session.commit()
    return project.id, {"Authorization": f"Bearer {issue_session(user.id)}"}, other.id


async def test_scope_preferences_and_last_received(workspace, client, monkeypatch):
    project, headers, other = workspace
    ts = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=15)
    reader = AsyncMock(
        return_value=[
            {
                "agent_id": "a",
                "trace_id": "abc",
                "created_at": ts,
                "telemetry_sdk_language": "python",
                "telemetry_sdk_name": "opentelemetry",
                "telemetry_sdk_version": "1.45.0",
                "metadata": {"secret": "hidden"},
            }
        ]
    )
    monkeypatch.setattr(diagnostics.async_reader, "latest_ingestion", reader)
    before = (await client.get(PATH, headers=headers)).json()
    assert before["warning_minutes"] is None
    assert [a["slug"] for a in before["agents"]] == ["assistant", "new"]
    assert set(reader.await_args.args[1]) == {"a", "b", ""}
    assert reader.await_args.args[0] == project
    assert not before["agents"][0]["inactive"]
    assert "hidden" not in str(before) and "tk_private" not in str(before)
    for invalid in (0, -1, True, 43201, "15", 1.2):
        response = await client.put(PATH, headers=headers, json={"warning_minutes": invalid})
        assert response.status_code == 422
    for minutes, expected in [(15, True), (60, False), (None, False)]:
        value = {"warning_minutes": minutes}
        assert (await client.put(PATH, headers=headers, json=value)).json() == value
        after = (await client.get(PATH, headers=headers)).json()
        assert after["warning_minutes"] == minutes
        seen, unseen = after["agents"]
        assert seen["inactive"] is expected and seen["last_trace_id"] == "abc"
        assert seen["sdk"] == "OpenTelemetry python 1.45.0"
        assert seen["last_received_at"].endswith(("Z", "+00:00"))
        assert unseen["last_received_at"] is None and not unseen["inactive"]
        foreign = (await client.get(PATH, headers={"X-Tracely-Key": "tk_other"})).json()
        assert foreign["project_id"] == other and foreign["warning_minutes"] is None
        assert [a["slug"] for a in foreign["agents"]] == ["foreign"]
    reader.return_value[0].update(
        telemetry_sdk_language="tk_private",
        telemetry_sdk_name="secret@example.com",
        telemetry_sdk_version="secret",
    )
    assert (await client.get(PATH, headers=headers)).json()["agents"][0]["sdk"] is None


async def test_no_cross_tenant_access_or_machine_mutations(workspace, client):
    _, headers, other = workspace
    assert (await client.get(PATH)).status_code == 401
    for auth, status in [
        ({"X-Tracely-Key": "tk_private"}, 403),
        ({**headers, "X-Tracely-Project": other}, 403),
        ({**headers, "X-Expected-Project": other}, 409),
    ]:
        assert (
            await client.put(PATH, headers=auth, json={"warning_minutes": 1})
        ).status_code == status
        assert (await client.post(PATH + "/check", headers=auth)).status_code == status


async def test_authenticated_edge_and_worker_errors_only(workspace, client, monkeypatch):
    project, _, other = workspace
    auth = {"X-Tracely-Key": "tk_private"}
    assert (await client.post("/v1/traces", content=b"broken")).status_code == 401
    assert not await diagnostics.recent_errors(project)
    r = await client.post("/v1/traces", content=b"\xff", headers=auth)
    assert r.status_code == 400
    monkeypatch.setattr(otlp, "quota_gate", AsyncMock(side_effect=HTTPException(429, "secret")))
    assert (await client.post("/v1/traces", content=b"", headers=auth)).status_code == 429
    sync = Mock()
    monkeypatch.setattr(diagnostics, "sync_redis", lambda: sync)
    monkeypatch.setattr(ingest.blobstore, "get_blob", Mock(side_effect=RuntimeError("failure")))
    with pytest.raises(RuntimeError):
        tasks.ingest_otlp_blob.run(project, "blob", "application/json")
    key, stamp = sync.set.call_args.args
    await diagnostics.async_redis().set(key, stamp, **sync.set.call_args.kwargs)
    errors = await diagnostics.recent_errors(project)
    assert [e["code"] for e in errors] == ["worker", "quota", "invalid_payload"]
    assert "secret" not in str(errors) and not await diagnostics.recent_errors(other)


async def test_unknown_is_not_healthy(workspace, client, monkeypatch):
    _, headers, _ = workspace
    monkeypatch.setattr(diagnostics, "async_redis", Mock(side_effect=OSError("private-url")))
    monkeypatch.setattr(
        diagnostics.async_reader, "latest_ingestion", AsyncMock(side_effect=OSError())
    )
    data = (await client.get(PATH, headers=headers)).json()
    assert data["agents"] is None and data["errors"] is None
    assert "private-url" not in str(data)
    assert (await client.post(PATH + "/check", headers=headers)).json()["status"] == "unavailable"
    r = await client.post("/v1/traces", content=b"\xff", headers=headers)
    assert r.status_code == 400


async def test_check_round_trips_through_real_auth_parser_mapper_and_worker(
    workspace, client, monkeypatch
):
    project, headers, other = workspace
    blobs, events = {}, []
    stamps = Mock()
    monkeypatch.setattr("tracely.services.selfcheck_service.stamp", stamps)
    monkeypatch.setattr(
        ingest.blobstore, "put_blob", lambda key, body, ct: blobs.update({key: body})
    )
    monkeypatch.setattr(ingest.blobstore, "get_blob", blobs.__getitem__)
    monkeypatch.setattr(tasks.ingest_otlp_blob, "delay", tasks.ingest_otlp_blob.run)

    def insert(rows):
        events.extend(rows)
        return len(rows)

    monkeypatch.setattr(ingest.spans, "insert_events", insert)
    monkeypatch.setattr(
        ingest.registry, "upsert_agent", lambda *a: pytest.fail("registered an agent")
    )
    monkeypatch.setattr(tasks.eval_debounce, "bump", lambda *a: pytest.fail("scheduled evaluation"))
    counted = Mock()
    monkeypatch.setattr(tasks.quota_service, "record_ingested_traces", counted)

    async def read(pid, tid):
        assert pid == project
        return [e for e in events if e["trace_id"] == tid and e["project_id"] == pid]

    monkeypatch.setattr(diagnostics.async_reader, "trace_spans", read)
    response = await client.post(
        PATH + "/check", headers=headers, json={"project_id": other, "url": "ignored"}
    )
    assert response.json()["status"] == "verified"
    assert "tk_private" not in response.text and "tk_private" not in str(blobs)
    stamps.assert_not_called()
    [event] = events
    assert event["internal_kind"] == "ingestion_check" and event["project_id"] == project
    counted.assert_called_once_with(project, [event["trace_id"]], {event["trace_id"]})
    assert (await client.post(PATH + "/check", headers=headers)).json()["status"] == "cooldown"
    assert len(events) == 1


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("wrong_span", "pending"),
        ("store_down", "read_failed"),
        ("quota", "quota"),
        ("bad_key", "unauthorized"),
        ("rejected", "delivery_failed"),
    ],
)
async def test_probe_never_reports_receipt_without_evidence(
    workspace, client, monkeypatch, mode, expected
):
    _, headers, _ = workspace
    monkeypatch.setattr(otlp, "ingest_otlp", Mock())
    monkeypatch.setattr(diagnostics, "_PROBE_TIMEOUT", 0.02)
    reader = AsyncMock(return_value=[{"span_id": "different"}])
    if mode == "store_down":
        reader.side_effect = RuntimeError("secret")
    if mode in ("quota", "rejected"):
        status = 429 if mode == "quota" else 503
        monkeypatch.setattr(
            otlp, "quota_gate", AsyncMock(side_effect=HTTPException(status, "secret"))
        )
    if mode == "bad_key":
        mint = AsyncMock(return_value=("gone", "tk_bad"))
        monkeypatch.setattr("tracely.api.routers.ingestion.ingest_keys.mint_internal", mint)
    monkeypatch.setattr(diagnostics.async_reader, "trace_spans", reader)
    response = await client.post(PATH + "/check", headers=headers)
    assert response.json()["status"] == expected
    assert "secret" not in response.text


async def test_check_needs_no_key_and_leaves_none_behind(workspace, client, monkeypatch, session):
    project, headers, _ = workspace
    await session.execute(delete(models.IngestKey).where(models.IngestKey.project_id == project))
    await session.commit()
    send = Mock()
    monkeypatch.setattr(otlp, "ingest_otlp", send)
    monkeypatch.setattr(diagnostics, "_PROBE_TIMEOUT", 0.02)
    monkeypatch.setattr(diagnostics.async_reader, "trace_spans", AsyncMock(return_value=[]))
    response = await client.post(PATH + "/check", headers=headers)
    assert response.json()["status"] == "pending"
    assert send.mock_calls
    left = await session.scalars(
        select(models.IngestKey).where(models.IngestKey.project_id == project)
    )
    assert left.all() == []
