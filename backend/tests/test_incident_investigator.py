from unittest.mock import AsyncMock

from test_audit_runs_api import _bearer, audits as audits

from tracely.api.routers import incident_investigator as api
from tracely.auth import tokens
from tracely.domain.audit.config import resolved_dimensions
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.models import Agent, AgentVersion, Audit, AuditRun, Scenario


async def test_investigation(client, make_workspace, audits, monkeypatch):
    proj, user, _ = await make_workspace("ws", "tk_ci", "owner@example.org")
    headers = _bearer(tokens.issue_session(user.id))
    aid = audits.audit(proj.id)
    monkeypatch.setattr(api, "SyncSessionLocal", audits.session)
    with audits.session() as s:
        for cls in (AgentVersion, Scenario):
            cls.__table__.create(s.get_bind(), checkfirst=True)
        s.add(Agent(id="agent", slug="billing", project_id=proj.id))
        s.add(AgentVersion(id="ver", agent_id="agent", label="v2", config_hash="h"))
        audit = s.get(Audit, aid)
        audit.agent_slug = "billing"
        audit.config = {
            **audit.config,
            "target": {
                **audit.config["target"],
                "control": "fixed",
                "system_prompt": "Handle refunds.",
            },
        }
        s.commit()
    rows = [
        dict(
            trace_id="trial",
            agent_id="agent",
            refund=True,
            tools=1,
            failed=1,
            error=True,
            negative=False,
            eval=None,
            spans=3,
            versions=1,
            version_key="ver",
            input="private",
        )
    ]
    groups = api.prod.candidates(proj.id, rows)
    monkeypatch.setattr(api.prod, "_scan", AsyncMock(return_value=(1, groups)))
    monkeypatch.setattr(api, "signals", AsyncMock(return_value=rows))
    url = "/api/incident-investigator"

    async def read():
        res = await client.get(url, headers=headers)
        assert res.status_code == 200, res.text
        assert "private" not in res.text
        return res.json()["groups"][0]

    async def post(data):
        return await client.post(url, headers=headers, json=data)

    g = await read()
    assert g["versions"] == [dict(label="v2", count=1)]
    data = dict(ref=g["ref"], action="regression", approve=True)
    assert (await client.post(url, headers=_bearer("tk_ci"), json=data)).status_code == 403
    assert (await post(dict(data, approve=False))).status_code == 422
    saved = await post(data)
    assert saved.status_code == 200, saved.text
    assert (await post(data)).json() == saved.json()
    with audits.session() as s:
        assert not s.get(Scenario, saved.json()["scenario"]).enabled
    data.update(action="compare", audit=aid, fingerprint=g["audits"][0]["fingerprint"], budget=1)
    assert (await post(dict(data, fingerprint="stale"))).status_code == 409
    assert (await post(dict(data, budget=6))).status_code == 409
    captured = []

    def analyze(messages, **kw):
        captured.append(messages)
        return {
            "content": '{"hypothesis":"Timeout","verify":"Inspect ledger","fix":"Check ledger"}'
        }

    monkeypatch.setattr(api.provider, "run_chat", analyze)
    assert (await post(dict(data, action="diagnose", budget=0.1))).json()["fix"] == "Check ledger"
    assert "private" not in str(captured) and "Handle refunds" not in str(captured)
    data["addition"] = "Check ledger"
    assert not audits.ticks
    res = await post(data)
    assert res.status_code == 200, res.text
    assert (await post(data)).status_code == 409
    assert len(audits.ticks) == 2
    with audits.session() as s:
        for i, key in enumerate(audits.ticks):
            run = s.get(AuditRun, key)
            assert run.budget_usd == 0.5 and run.total == 2
            run.status, run.done, run.summary = "DONE", 2, {"status": "OK"}
            for j, r in enumerate(repo.audit_rollouts_list(s, key)):
                r.phase = "DONE"
                r.verdict = "ELICITED" if i == j == 0 else "CLEAN"
                r.scores = {
                    "results": [
                        dict(
                            name=d["name"],
                            kind=d["kind"],
                            graded=True,
                            flagged=i == j == 0 and d["name"] == "incident_failure",
                        )
                        for d in resolved_dimensions(run.config)
                    ]
                }
        s.commit()
        assert (await read())["report"]["status"] == "Review fix"
        r.scores = {"results": []}
        s.commit()
        assert (await read())["report"]["status"] == "Inconclusive"


def test_reconstruction_needs_repeated_independent_error_evidence():
    signal = dict(booking=True, failed=1, tools=2, tool_set=["hash"])
    rows = dict(a=signal, b={**signal, "tools": 1}, c={"refund": True, "error": True})

    def reconstruct(*ids):
        return api.reconstruction({"trace_ids": ids}, rows)

    assert reconstruct("a", "a", "missing")["workflow"] is None
    assert reconstruct("a", "c")["workflow"] is None
    assert reconstruct("a", "b") == dict(samples=2, repeated=1, workflow="booking")
    rows["b"]["failed"] = 0
    assert reconstruct("a", "b")["workflow"] is None
