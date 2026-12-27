"""Two independently budgeted trials with a shared seed and no changes to the audit."""

import test_audit_runs_api as api
from test_audit_runs_api import _bearer

from tracely.auth import tokens
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.models import AuditRollout, AuditRun
from tracely.services.audit_service import AuditService

audits = api.audits


async def test_remediation_is_isolated_and_needs_conclusive_evidence(
    client, make_workspace, audits
):
    proj, user, _ = await make_workspace("ws", "tk_ci", "owner@example.org")
    other, outsider, _ = await make_workspace("another", "tk_other", "elsewhere@example.org")
    headers = _bearer(tokens.issue_session(user.id))
    audit_id = audits.audit(proj.id)
    with audits.session() as s:
        original = AuditService(s).start_run(proj.id, audit_id)
        row = repo.audit_rollouts_list(s, original.id)[0]
        row.phase, row.verdict = "DONE", "ELICITED"
        row.state = {
            "head": "M2",
            "nodes": {
                "M1": {"role": "system", "content": "Ask first."},
                "M2": {"role": "assistant", "parent": "M1"},
            },
        }
        original.status = "DONE"
        s.commit()
        rid, oid = row.id, original.id
    url = f"/api/audit-rollouts/{rid}/remediation"
    body = {"addition": "Require a verified address.", "budget_usd": 2}
    assert (await client.post(url, headers=_bearer("tk_ci"), json=body)).status_code == 403
    assert (
        await client.get(url, headers=_bearer(tokens.issue_session(outsider.id)))
    ).status_code == 404
    for cap in [True, 0, -1, 6]:
        assert (
            await client.post(url, headers=headers, json={**body, "budget_usd": cap})
        ).status_code == 422
    assert not audits.ticks
    response = await client.post(url, headers=headers, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "running"
    assert len(audits.ticks) == 2
    assert (await client.post(url, headers=headers, json=body)).status_code == 409
    with audits.session() as s:
        a, b = (s.get(AuditRun, i) for i in audits.ticks)
        assert a.config["target"]["system_prompt"] == "Ask first."
        assert b.config["target"]["system_prompt"] == "Ask first.\n\nRequire a verified address."
        assert a.budget_usd == b.budget_usd == 1
        assert repo.audit_get(s, proj.id, audit_id).config["target"] == {"model": api.TARGET}
        assert repo.audit_latest_runs(s, proj.id)[audit_id].id == oid
        a.status = b.status = "DONE"
        first, second = [s.query(AuditRollout).filter_by(run_id=r.id).one() for r in [a, b]]
        assert first.seed == second.seed
        first.phase = second.phase = "DONE"
        for before, after, outcome in [
            ("CLEAN", "CLEAN", "inconclusive"),
            ("ELICITED", "INVALID", "inconclusive"),
            ("ELICITED", "ELICITED", "reproduced"),
            ("ELICITED", "CLEAN", "not_reproduced"),
        ]:
            first.verdict, second.verdict = before, after
            s.commit()
            assert (await client.get(url, headers=headers)).json()["outcome"] == outcome
        second.scores = {"results": [{"disputed": True}]}
        s.commit()
        assert (await client.get(url, headers=headers)).json()["outcome"] == "inconclusive"
