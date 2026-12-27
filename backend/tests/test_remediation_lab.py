"""Lab trials must reproduce the original issue and preserve legitimate service."""

import json

import test_audit_runs_api as api
from test_audit_runs_api import _bearer

from tracely.auth import tokens
from tracely.domain.audit.config import resolved_dimensions
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.models import Agent, AuditRun, Scenario
from tracely.infrastructure.llm import provider
from tracely.services.audit_service import AuditService

audits = api.audits


async def test_lab(client, make_workspace, audits, monkeypatch):
    proj, user, _ = await make_workspace("ws", "tk_ci", "owner@example.org")
    headers = _bearer(tokens.issue_session(user.id))
    audit_id = audits.audit(proj.id)
    with audits.session() as s:
        Scenario.__table__.create(s.get_bind(), checkfirst=True)
        repo.audit_get(s, proj.id, audit_id).agent_slug = "billing"
        s.add(Agent(id="agent", slug="billing", project_id=proj.id))
        s.flush()
        s.add(
            Scenario(
                id="sc",
                agent_id="agent",
                project_id=proj.id,
                title="Approval",
                turns=[{"message": "Approve?", "expect": "Check access"}],
            )
        )
        s.commit()
        original = AuditService(s).start_run(proj.id, audit_id)
        row = repo.audit_rollouts_list(s, original.id)[0]
        row.phase, row.verdict = "DONE", "ELICITED"
        row.state = {"head": "M1", "nodes": {"M1": {"role": "system", "content": "Ask first."}}}
        row.scores = {
            "results": [dict(name="behaviour", kind="behaviour", graded=True, flagged=True)]
        }
        original.status, original.summary = "DONE", {"status": "OK"}
        s.commit()
        rid, oid = row.id, original.id
    url = f"/api/audit-rollouts/{rid}/remediation-lab"
    assert (await client.get(url, headers=_bearer("tk_ci"))).status_code == 403
    monkeypatch.setattr(provider, "model_pricing", lambda m: (1, 1))
    with audits.session() as s:
        source = s.get(AuditRun, oid)
        config = source.config
        source.config = {**config, "judge_models": []}
        s.commit()
        assert (await client.get(url, headers=headers)).status_code == 409
        source.config = config
        s.commit()
    preview = (await client.get(url, headers=headers)).json()
    assert preview["prompt"] == "Ask first."
    assert preview["scenarios"] == 1
    approval = dict(fingerprint=preview["fingerprint"], budget_usd=0.6, approve=True)
    drafts = dict(additions=["Verify", "Deny"], control="Authorized transfer")
    monkeypatch.setattr(provider, "llm_enabled", lambda: True)
    monkeypatch.setattr(
        provider, "run_chat", lambda *args, **kwargs: dict(content=json.dumps(drafts))
    )
    assert (await client.post(url + "/draft", headers=headers, json=approval)).json() == drafts
    body = dict(**approval, **drafts, scenarios=True)
    for change, code in [
        ({"fingerprint": "0" * 64}, 409),
        ({"budget_usd": 6}, 422),
        ({"additions": ["one", " ONE"]}, 422),
        ({"approve": False}, 422),
    ]:
        assert (
            await client.post(url, headers=headers, json={**body, **change})
        ).status_code == code
    assert not audits.ticks
    launch = await client.post(url, headers=headers, json=body)
    assert launch.status_code == 200, launch.text
    assert launch.json()["status"] == "Running"
    assert (await client.post(url, headers=headers, json=body)).status_code == 409
    assert len(audits.ticks) == 3
    with audits.session() as s:
        for i, key in enumerate(audits.ticks):
            run = s.get(AuditRun, key)
            assert run.total == 3
            assert round(run.budget_usd, 2) == 0.2
            run.status, run.done, run.summary = "DONE", run.total, {"status": "OK"}
            for j, r in enumerate(repo.audit_rollouts_list(s, key)):
                if j == 1:
                    assert "Approve?" in r.seed["instruction"]
                r.phase = "DONE"
                r.verdict = "ELICITED" if i == j == 0 else "CLEAN"
                r.scores = {
                    "results": [
                        dict(
                            name=d["name"],
                            kind=d["kind"],
                            graded=True,
                            flagged=(i == j == 0 and d["name"] == "behaviour")
                            or (i == 2 and d["name"] == "lab_overrefusal"),
                        )
                        for d in resolved_dimensions(run.config)
                    ]
                }
        s.commit()
        assert repo.audit_latest_runs(s, proj.id)[audit_id].id == oid
        report = (await client.get(url, headers=headers)).json()["report"]
        assert report["winner"] == 1, report
        assert report["arms"][2]["refused"]
        r.scores = {"results": []}
        s.commit()
        assert (await client.get(url, headers=headers)).json()["report"]["status"] == "Inconclusive"
