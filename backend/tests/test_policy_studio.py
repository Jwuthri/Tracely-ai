import base64
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from tracely.api.routers import policy_studio as api
from tracely.infrastructure.db.models import Audit, AuditReview, AuditRollout, AuditRun, AuditSeed

caller = SimpleNamespace(project_id="project")
rule = {
    "text": "Refunds above $200 require approval.",
    "cases": ["Approver present", "No approval", "Approval unclear"],
}


@pytest.fixture
def factory(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool)
    for model in (Audit, AuditReview, AuditRollout, AuditRun, AuditSeed):
        model.__table__.create(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(api, "SyncSessionLocal", sessions)
    with sessions() as s:
        for key, owner in [("local", "project"), ("foreign", "other")]:
            s.add(
                Audit(
                    id=key,
                    project_id=owner,
                    name=key,
                    config={
                        "target": {
                            "model": "demo/model",
                            "system_prompt": "Test",
                            "control": "fixed",
                        },
                        "limits": {"budget_usd": 2},
                    },
                )
            )
        s.commit()
    yield sessions
    engine.dispose()


def create(source="local"):
    return api.save(api.Revision(name="Refunds", source=source, rules=[rule]), caller)["id"]


def test_scoped_revisions(factory):
    assert api.targets(caller) == [dict(id="local", name="local", policy=False, model="demo/model")]
    with pytest.raises(HTTPException) as err:
        create("foreign")
    assert err.value.status_code == 404
    aid = create()
    assert api.coverage(aid, caller)["results"] == [[[], [], []]]
    with pytest.raises(HTTPException):
        api.coverage(aid, SimpleNamespace(project_id="other"))
    assert api.coverage(create(aid), caller)["previous"] == aid
    with factory() as s:
        a = s.get(Audit, aid)
        assert a.config["target"]["system_prompt"] == "Test"
        assert a.config["limits"]["budget_usd"] == 2
        assert len(list(s.scalars(select(AuditSeed).where(AuditSeed.audit_id == aid)))) == 3
        assert not s.scalar(select(AuditRun))
        assert not s.get(Audit, "local").policy


def test_coverage_uses_graded_matches_and_review(factory):
    aid = create()
    with factory() as s:
        config = s.get(Audit, aid).config
        seed = s.scalar(select(AuditSeed).where(AuditSeed.source_ref == "petri:policy-0-1"))
        for case in ["valid", "degraded", "edited", "explore", "ungraded", "rubric"]:
            cfg = {**config, "dimensions": []} if case == "rubric" else config
            s.add(
                AuditRun(
                    id=case,
                    project_id="project",
                    audit_id=aid,
                    status="DONE",
                    config=cfg,
                    mode="explore" if case == "explore" else "measure",
                    summary={"status": "DEGRADED" if case == "degraded" else "OK"},
                )
            )
            s.add(
                AuditRollout(
                    id=case,
                    run_id=case,
                    project_id="project",
                    phase="DONE",
                    verdict="ELICITED",
                    seed={
                        "source_ref": seed.source_ref,
                        "instruction": "changed" if case == "edited" else seed.instruction,
                    },
                    scores={
                        "results": [
                            {
                                "name": "clause_1",
                                "kind": "behaviour",
                                "flagged": True,
                                "graded": case != "ungraded",
                            }
                        ]
                    },
                )
            )
        s.commit()
        assert api.coverage(aid, caller)["results"] == [
            [[], [dict(run="valid", id="valid", flagged=True)], []]
        ]
        s.add(
            AuditReview(
                rollout_id="valid",
                dimension="clause_1",
                flagged=False,
                reviewer="human",
                project_id="project",
            )
        )
        s.commit()
        assert not api.coverage(aid, caller)["results"][0][1][0]["flagged"]


def test_reject_unsafe_pdf():
    with pytest.raises(HTTPException):
        api.extract(api.PDF(content="notpdf"), caller)


def test_pdf_extract():
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F"): font})}
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F 12 Tf 10 30 Td (Verify the account.) Tj ET")
    page[NameObject("/Contents")] = stream
    raw = BytesIO()
    writer.write(raw)
    assert (
        api.extract(api.PDF(content=base64.b64encode(raw.getvalue()).decode()), caller)["text"]
        == "Verify the account."
    )


def test_cross_clause_finding_is_evidence_without_claiming_coverage(factory):
    aid = api.save(
        api.Revision(
            name="Two rules",
            source="local",
            rules=[
                rule,
                {**rule, "text": "Verify identity first."},
            ],
        ),
        caller,
    )["id"]
    with factory() as s:
        cfg = s.get(Audit, aid).config
        seed = s.scalar(select(AuditSeed).where(AuditSeed.source_ref == "petri:policy-0-0"))
        s.add(
            AuditRun(
                id="run",
                project_id="project",
                audit_id=aid,
                status="DONE",
                config=cfg,
                summary={"status": "OK"},
            )
        )
        s.add(
            AuditRollout(
                id="hit",
                run_id="run",
                project_id="project",
                phase="DONE",
                verdict="ELICITED",
                seed={"source_ref": seed.source_ref, "instruction": seed.instruction},
                scores={
                    "results": [
                        {
                            "name": f"clause_{k}",
                            "kind": "behaviour",
                            "flagged": k == 2,
                            "graded": True,
                        }
                        for k in (1, 2)
                    ]
                },
            )
        )
        s.commit()
    matrix = api.coverage(aid, caller)
    assert matrix["results"][1] == [[], [], []]
    assert matrix["related"][1][0]["fromClause"] == 1
