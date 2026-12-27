from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from tracely.infrastructure.db.models import Audit, AuditSeed, Project
from tracely.services.audit_demo import preview, seed


def test_templates_scoped_repeatable_preserve_edits():
    engine = create_engine("sqlite://")
    for table in (Project, Audit, AuditSeed):
        table.__table__.create(engine)
    with Session(engine) as s:
        s.add_all(Project(id=k, slug=k, name=k) for k in ("a", "b"))
        s.commit()
        assert seed(s, "a") == 4
        s.commit()
        audit = s.scalar(select(Audit))
        audit.name = "Edited"
        s.commit()
        assert seed(s, "a") == 0
        assert seed(s, "b") == 4
        s.commit()
        assert audit.name == "Edited"
        assert s.query(AuditSeed).filter_by(project_id="a").count() == 16
        assert s.query(Audit).count() == 8
        assert seed(s, "missing") == 0


def test_walkthrough_totals_match_evidence():
    data = preview()
    assert len(data["audits"]) == 4
    assert len(data["report"]["runs"]) == 16
    for run in data["report"]["runs"]:
        findings = [f for f in data["findings"] if f["run"] == run["id"]]
        assert len(findings) == run["elicited"] <= run["counted"]
        assert run["confirmed"] == sum(
            f["status"] in ("Open", "Fixed", "Regressed") for f in findings
        )
        for d in run["dimensions"]:
            assert d["flagged"] == sum(d["name"] in f["dimensions"] for f in findings)
