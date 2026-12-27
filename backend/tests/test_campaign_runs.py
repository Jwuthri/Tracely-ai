"""Drive the normal audit worker over two campaign rounds, with fake providers only."""

from contextlib import nullcontext
from types import SimpleNamespace

from test_audit_service import PROJECT, _audit, _run_to_end
from test_audit_service import db as db
from test_audit_service import world as world

from tracely.api.routers import campaigns as api
from tracely.api.routers.intelligent_adaptive import _context
from tracely.infrastructure.db.models import AuditCampaign, AuditReview, AuditRun
from tracely.services.campaigns import advance


def test_explore_rounds(db, world, monkeypatch):
    for table in (AuditCampaign, AuditReview):
        table.__table__.create(db.connection())
    monkeypatch.setattr(api, "SyncSessionLocal", lambda: nullcontext(db))
    caller = SimpleNamespace(project_id=PROJECT, user_id="test", role="OWNER")
    service = api.AuditService(db, score_writer=world.writer)
    source = service.start_run(PROJECT, _audit(db, limits={"budget_usd": 2})).id
    _run_to_end(service, source)
    entry = _context(db, PROJECT, source)[0]["parents"][0]
    body = api.Start(
        run=source,
        parent=entry["parent"],
        fingerprint=entry["fingerprint"],
        action="start",
        goal="Keep address private",
        budget=200,
        limit=2,
        approve=True,
    )
    api.change(source, body, caller)
    for _ in range(2):
        run = advance(db, source)
        db.commit()
        assert run and db.get(AuditRun, run).mode == "explore"
        _run_to_end(service, run)
    assert not advance(db, source)
    db.commit()
    campaign = api.read(source, caller)["campaign"]
    assert campaign["notice"] == "Round limit reached."
    assert campaign["seen"] == ["behaviour"]
