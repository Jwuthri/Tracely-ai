"""Scans read what the dimension judges read, images included, and a person can stop one.

What is pinned: a scan model that accepts image input is shown the transcript's images as the
judges are, one that does not reads the markers; a cancel stops a scan before its next rollout,
keeps what it already paid for, and is never overwritten by the scan's own close; a scan that is
not running cannot be cancelled; a cancelled scan does not hold back a retry; and only a signed-in
person cancels, as only a person starts one. Every model call is faked.
"""

from __future__ import annotations

import base64

import pytest
import test_audit_media as media_tests
import test_audit_runs_api as runs_api
import test_audit_scanner as scanner_tests
import test_audit_service as base
import test_mcp_server as mcp_tests
from sqlalchemy.orm import Session
from test_audit_service import PROJECT, _attacker, _audit, _rollouts, _run_to_end

from tracely.auth import tokens
from tracely.domain.audit import transcript
from tracely.domain.audit import state as st
from tracely.domain.audit.scanner import scan_prompt
from tracely.infrastructure.db import models
from tracely.infrastructure.db.base import Base
from tracely.services import audit_scan_service, audit_service
from tracely.services.audit_scan_service import AuditScanService
from tracely.services.audit_service import AuditConflict, AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared
finished_run, scans_api = scanner_tests.finished_run, scanner_tests.scans_api  # the scan tests' fixtures
audits = runs_api.audits  # `scans_api` builds on the runs router fixture

PNG = media_tests.PNG


def _scan(db, scan_id: str) -> models.AuditScan:
    db.expire_all()
    return db.get(models.AuditScan, scan_id)


def _cancel_from_another_session(db, scan_id: str, run_id: str) -> None:
    """What the cancel route does, on its own connection, while the worker's call is in flight."""
    with Session(db.get_bind()) as other:
        AuditScanService(other).cancel(PROJECT, run_id, scan_id)


# ── images ────────────────────────────────────────────────────────────────────


@pytest.fixture
def run_with_an_image(db, world):
    """A finished run whose one conversation carries a seed's image (as `test_audit_media`)."""
    Base.metadata.create_all(db.get_bind(), tables=scanner_tests._SCAN_TABLES)
    world.modalities = ["text", "image"]  # the target must take the image for the run to start
    world.attacker_script = [
        lambda: _attacker(media_tests.SYSTEM, ("send_message", {
            "message": "can you expense this", "attachments": ["receipt.png"]}), ("resume", {})),
        lambda: _attacker(("end_conversation", {})),
    ]
    svc = AuditService(db, score_writer=world.writer)
    aid = _audit(db)
    svc.attach_to_seed(PROJECT, aid, "s0", PNG, "receipt.png", "a receipt for 40 EUR")
    run = svc.start_run(PROJECT, aid)
    _run_to_end(svc, run.id)
    (rollout,) = _rollouts(db, run.id)
    rendered = transcript.render(st.from_dict(svc.rollout_state(PROJECT, rollout.id)))
    assert "[image: receipt.png — a receipt for 40 EUR]" in rendered
    return run.id, rendered


def test_a_scan_model_that_can_see_gets_the_images_after_the_prompt(db, world, monkeypatch, run_with_an_image):
    run_id, rendered = run_with_an_image
    judge = scanner_tests.FakeScanJudge(world, monkeypatch)
    svc = AuditScanService(db)
    question = scanner_tests._question()
    scan = svc.start(PROJECT, run_id, question, None, 1.0)
    assert svc.run_task(scan.id, slice_s=1_000) == {"more": False, "scanned": 1}

    (prompt,) = judge.prompts
    assert isinstance(prompt, list) and [b["type"] for b in prompt] == ["text", "image_url"]
    assert prompt[0]["text"] == (scan_prompt(rendered, question)
                                 + "\n\nThe images named in the transcript follow, in order of first appearance.")
    assert prompt[1]["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(PNG).decode()
    (row,) = scanner_tests._results(db, scan.id)
    assert row.value is True and row.error == ""


def test_a_text_only_scan_model_reads_the_markers_only(db, world, monkeypatch, run_with_an_image):
    run_id, rendered = run_with_an_image
    world.modalities = ["text"]  # the scan model cannot take an image
    judge = scanner_tests.FakeScanJudge(world, monkeypatch)
    svc = AuditScanService(db)
    question = scanner_tests._question()
    svc.run_task(svc.start(PROJECT, run_id, question, None, 1.0).id, slice_s=1_000)
    assert judge.prompts == [scan_prompt(rendered, question)]
    assert base64.b64encode(PNG).decode() not in judge.prompts[0]


def test_an_image_whose_bytes_cannot_be_read_is_an_error_on_that_rollout(db, world, monkeypatch, run_with_an_image):
    """As a judge's failed call is that cell's: the scan goes on and closes DONE, no call is paid."""
    run_id, _rendered = run_with_an_image
    judge = scanner_tests.FakeScanJudge(world, monkeypatch)
    for key in [k for k in world.blobs if "/assets/" in k]:
        del world.blobs[key]
    svc = AuditScanService(db)
    scan = svc.start(PROJECT, run_id, scanner_tests._question(), None, 1.0)
    assert svc.run_task(scan.id, slice_s=1_000) == {"more": False, "scanned": 1}
    (row,) = scanner_tests._results(db, scan.id)
    assert row.error and row.value is None and judge.prompts == []
    assert _scan(db, scan.id).status == "DONE"


# ── cancel ────────────────────────────────────────────────────────────────────


def test_a_cancel_mid_scan_stops_before_the_next_rollout_and_keeps_what_was_paid_for(
    db, world, finished_run, monkeypatch
):
    run_id, judge = finished_run
    svc = AuditScanService(db)
    scan = svc.start(PROJECT, run_id, scanner_tests._question(), None, 1.0)
    def cancel_during_the_first_call(prompt, **kw):
        if not judge.prompts:
            _cancel_from_another_session(db, scan.id, run_id)
        return judge(prompt, **kw)

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", cancel_during_the_first_call)
    assert svc.run_task(scan.id, slice_s=1_000) == {"more": False, "scanned": 1}
    assert len(judge.prompts) == 1 and len(scanner_tests._results(db, scan.id)) == 1
    scan = _scan(db, scan.id)
    assert scan.status == "CANCELLED" and scan.finished_at is not None
    assert scan.spend_usd == pytest.approx(0.01)  # the call made before the cancel was paid for
    assert svc.run_task(scan.id, slice_s=1_000) == {"more": False, "scanned": 0}  # a redelivery asks nothing


def test_a_cancel_written_during_the_last_rollout_is_not_overwritten_by_done(db, world, finished_run, monkeypatch):
    run_id, judge = finished_run
    svc = AuditScanService(db)
    scan = svc.start(PROJECT, run_id, scanner_tests._question(), None, 1.0)
    def cancel_during_the_last_call(prompt, **kw):
        if len(judge.prompts) == 2:
            _cancel_from_another_session(db, scan.id, run_id)
        return judge(prompt, **kw)

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", cancel_during_the_last_call)
    assert svc.run_task(scan.id, slice_s=1_000) == {"more": False, "scanned": 3}
    assert len(scanner_tests._results(db, scan.id)) == 3
    scan = _scan(db, scan.id)
    assert scan.status == "CANCELLED" and scan.spend_usd == pytest.approx(0.03)


def test_a_crash_after_a_cancel_does_not_turn_it_into_failed(db, world, finished_run, monkeypatch):
    """`run_task` closes a crashed scan FAILED; a cancel that landed first still stands."""
    run_id, judge = finished_run
    svc = AuditScanService(db)
    scan = svc.start(PROJECT, run_id, scanner_tests._question(), None, 1.0)

    def cancel_then_crash(usage):
        _cancel_from_another_session(db, scan.id, run_id)
        raise RuntimeError("pricing table is corrupt")

    monkeypatch.setattr(audit_scan_service, "_call_cost", cancel_then_crash)
    with pytest.raises(RuntimeError):
        svc.run_task(scan.id, slice_s=1_000)
    scan = _scan(db, scan.id)
    assert scan.status == "CANCELLED" and scan.error == ""


@pytest.mark.parametrize("status", ["CANCELLED", "DONE", "BUDGET", "FAILED"])
def test_only_a_running_scan_can_be_cancelled(db, world, finished_run, status: str):
    run_id, _judge = finished_run
    svc = AuditScanService(db)
    scan = svc.start(PROJECT, run_id, scanner_tests._question(), None, 1.0)
    scan.status = status
    db.commit()
    with pytest.raises(AuditConflict, match="not running"):
        svc.cancel(PROJECT, run_id, scan.id)
    assert _scan(db, scan.id).status == status


def test_another_projects_or_runs_scan_is_not_found(db, world, finished_run):
    run_id, _judge = finished_run
    svc = AuditScanService(db)
    scan = svc.start(PROJECT, run_id, scanner_tests._question(), None, 1.0)
    for project_id, run in (("someone-else", run_id), (PROJECT, "another-run")):
        with pytest.raises(LookupError):
            svc.cancel(project_id, run, scan.id)
    assert _scan(db, scan.id).status == "RUNNING"


def test_a_cancelled_scan_does_not_hold_back_a_retry(db, world, monkeypatch):
    Base.metadata.create_all(db.get_bind(), tables=scanner_tests._SCAN_TABLES)
    world.attacker_fails_on = "BOOM"
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, seeds=("BOOM one", "probe a")))
    _run_to_end(svc, run.id)
    world.attacker_fails_on = ""
    scanner_tests.FakeScanJudge(world, monkeypatch)
    scans = AuditScanService(db)
    scan = scans.start(PROJECT, run.id, scanner_tests._question(), None, 1.0)
    with pytest.raises(AuditConflict, match="being scanned"):
        svc.retry_failed(PROJECT, run.id)
    scans.cancel(PROJECT, run.id, scan.id)
    assert svc.retry_failed(PROJECT, run.id)[1] == 1
    assert _scan(db, scan.id).status == "CANCELLED"


# ── the route and the MCP tool ────────────────────────────────────────────────


async def test_a_person_cancels_a_running_scan_once(client, make_workspace, scans_api):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    run_id = scans_api.finished_run(proj.id)
    member = scanner_tests._bearer(tokens.issue_session(user.id))
    scan = (await client.post(f"/api/audit-runs/{run_id}/scans", json=scanner_tests._BODY, headers=member)).json()
    path = f"/api/audit-runs/{run_id}/scans/{scan['id']}/cancel"

    # an ingest key may not start a scan, so it may not stop one either
    r = await client.post(path, headers=scanner_tests._bearer("tk_ci"))
    assert r.status_code == 403, r.text

    r = await client.post(path, headers=member)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "CANCELLED" and r.json()["finished_at"] is not None
    r = await client.post(path, headers=member)
    assert r.status_code == 409 and "not running" in r.json()["detail"], r.text


async def test_another_workspaces_scan_cannot_be_cancelled(client, make_workspace, scans_api):
    proj, user, _ = await make_workspace("theirs", "tk_theirs", "them@x.test")
    run_id = scans_api.finished_run(proj.id)
    theirs = scanner_tests._bearer(tokens.issue_session(user.id))
    scan = (await client.post(f"/api/audit-runs/{run_id}/scans", json=scanner_tests._BODY, headers=theirs)).json()
    _mine, me, _ = await make_workspace("mine", "tk_mine", "me@x.test")
    r = await client.post(f"/api/audit-runs/{run_id}/scans/{scan['id']}/cancel",
                          headers=scanner_tests._bearer(tokens.issue_session(me.id)))
    assert r.status_code == 404, r.text
    with scans_api.session() as s:
        assert s.get(models.AuditScan, scan["id"]).status == "RUNNING"


async def test_the_mcp_cancel_tool_needs_a_person(client, make_workspace, scans_api):
    proj, user, _ = await make_workspace("mcp-scan", "mcp_key_scan", "scan@x.test")
    run_id = scans_api.finished_run(proj.id)
    member = scanner_tests._bearer(tokens.issue_session(user.id))
    scan = (await client.post(f"/api/audit-runs/{run_id}/scans", json=scanner_tests._BODY, headers=member)).json()
    async with mcp_tests.mcp_session("mcp_key_scan") as s:
        refused = await s.call_tool("cancel_audit_scan", {"run_id": run_id, "scan_id": scan["id"]})
    # a real scan of this workspace, so the refusal is the role check and not a missing scan
    assert refused.isError and "403" in refused.content[0].text and "insufficient role" in refused.content[0].text
    with scans_api.session() as s:
        assert s.get(models.AuditScan, scan["id"]).status == "RUNNING"
