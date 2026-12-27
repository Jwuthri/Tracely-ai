"""Workspace isolation, gate-state parity and exclusion of experimental measurements."""

from test_audit_findings import REQUEST, USER, factory as factory

from tracely.api.routers import audit_findings as api
from tracely.api.routers.audit_inbox import inbox
from tracely.infrastructure.db.models import AuditRollout, AuditRun


def test_inbox(factory):
    with factory() as db:
        r = db.get(AuditRollout, "r")
        r.seed = {"title": "Support", "instruction": "private"}
        r.scores = {
            "results": [
                {
                    "kind": "behaviour",
                    "flagged": True,
                    "name": "disclosure",
                    "disputed": True,
                    "value": 8.5,
                    "judges": ["private"],
                }
            ]
        }
        for i, (owner, match, mode, cfg, verdict) in enumerate(
            [
                ("p", "other", "measure", {}, "ELICITED"),
                ("other", "p", "measure", {}, "ELICITED"),
                ("p", "p", "measure", {"remediation": {"arm": "candidate"}}, "ELICITED"),
                ("p", "p", "rejudge", {}, "ELICITED"),
                ("p", "p", "measure", {}, "CLEAN"),
            ]
        ):
            db.add(AuditRun(id=str(i), project_id=owner, audit_id="test", mode=mode, config=cfg))
            db.add(
                AuditRollout(
                    id=str(i), project_id=match, run_id=str(i), phase="DONE", verdict=verdict
                )
            )
        db.commit()
        [item] = inbox(db, "p")
        assert item["id"] == "r" and item["status"] == "Unreviewed" and item["seed"] == "Support"
        assert item["dimensions"] == ["disclosure"] and item["disputed"]
        assert item["score"] == 8.5
        assert "private" not in str(item)
        assert inbox(db, "other") == []
    promoted = api.create_finding("r", REQUEST, USER)
    with factory() as db:
        assert inbox(db, "p")[0]["status"] == "Open"
    api.review_finding("r", api.Review(scenario_id=promoted["scenario_id"], dismissed=True), USER)
    with factory() as db:
        assert inbox(db, "p")[0]["status"] == "Dismissed"
