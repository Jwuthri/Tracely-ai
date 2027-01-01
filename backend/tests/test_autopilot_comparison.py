import os
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from test_audit_runs_api import _bearer, audits as audits
from test_span_store_pg import NOW, P, _span, store as store

from tracely.api.routers import autopilot_comparison as api
from tracely.auth import tokens
from tracely.domain.audit.config import resolved_dimensions
from tracely.infrastructure.db import repositories
from tracely.infrastructure.db.models import Agent, AgentVersion, Audit, AuditRun, Scenario
from tracely.services import autopilot as ap
from tracely.services.petri_workflows import variations


@pytest.mark.parametrize(
    "signal",
    [
        "Tool failure",
        "Runtime error",
        "Negative feedback",
        "Failed evaluation",
        "Unusually long trace",
    ],
)
def test_fictional_variations(signal):
    cases = variations(dict(title="private booking", reasons=[signal]))
    assert len({c["instruction"] for c in cases}) == 3
    assert all("York" in c["instruction"] and "private" not in str(c) for c in cases)
    assert cases[-1]["title"] == "Authorized request"


async def test_review_loop(client, make_workspace, audits, monkeypatch):
    project, user, _ = await make_workspace("ws", "tk_ci", "pilot@example.org")
    p = project.id
    headers = _bearer(tokens.issue_session(user.id))
    audit_id = audits.audit(p, target={"control": "fixed", "system_prompt": "Manage refunds."})
    for module in (ap, api):
        monkeypatch.setattr(module, "SyncSessionLocal", audits.session)
    with audits.session() as s:
        for cls in (AgentVersion, Scenario, ap.Autopilot):
            cls.__table__.create(s.get_bind(), checkfirst=True)
        for agent in ("billing", "support"):
            s.add(Agent(id=agent, slug=agent, project_id=p))
            s.add(AgentVersion(id=agent, agent_id=agent, label="v2", config_hash="hash"))
        s.get(Audit, audit_id).agent_slug = "billing"
        s.commit()

    def sample(*rows):
        return ap.versioned_sample(
            p,
            [
                dict(
                    agent_id="billing",
                    trace_id=f"private-{i}",
                    tools=2,
                    failed=1,
                    error=True,
                    negative=False,
                    refund=True,
                    eval=None,
                    spans=4,
                    versions=n,
                    version_key=key,
                    ts=ts,
                )
                for i, (ts, key, n) in enumerate(rows)
            ],
        )

    old = datetime.now(UTC) - timedelta(hours=1)
    state = ap.save(p, "", sample=sample((old, "billing", 1), (old, "billing", 1)))
    ref = state["history"][0]["patterns"][0]["ref"]
    query = dict(ref=ref, revision=state["revision"])
    url = "/api/autopilot/comparison"

    async def read():
        res = await client.get(url, params=query, headers=headers)
        assert res.status_code == 200, res.text
        assert "private-" not in res.text and "Manage refunds" not in res.text
        return res.json()

    async def post(**body):
        return await client.post(url, json={**query, "approve": True, **body}, headers=headers)

    preview = await read()
    assert not audits.ticks and preview["versions"] == {"billing": "v2"}
    launch = dict(
        action="compare",
        audit=audit_id,
        fingerprint=preview["audits"][0]["fingerprint"],
        budget=1,
        addition="Verify the ledger.",
        pair="",
    )
    assert (
        await client.post(url, json=dict(**query, **launch, approve=True), headers=_bearer("tk_ci"))
    ).status_code == 403
    for patch, status in [
        ({"approve": False}, 422),
        ({"revision": "old"}, 409),
        ({"fingerprint": "f" * 64}, 409),
        ({"budget": 6}, 409),
        ({"addition": " "}, 422),
    ]:
        assert (await post(**{**launch, **patch})).status_code == status
    res = await post(**launch)
    assert res.status_code == 200, res.text
    assert (await post(**launch)).status_code == 409
    assert len(audits.ticks) == 2
    report = (await read())["report"]
    pair = report["pair"]
    assert report["status"] == "Running"
    assert (await post(action="draft", pair=pair)).status_code == 409

    def grade(baseline=(1,), candidate=(), dispute=False, refuse=False, miss=False):
        with audits.session() as s:
            for i, key in enumerate(audits.ticks):
                run = s.get(AuditRun, key)
                assert run.total == 3 and run.budget_usd == 0.5
                assert run.config["target"]["system_prompt"] == "Manage refunds." + (
                    "\n\nVerify the ledger." if i else ""
                )
                if i == 0:
                    ids = run.config["selection"]["seed_ids"]
                else:
                    assert ids == run.config["selection"]["seed_ids"]
                run.status, run.done, run.summary = "DONE", 3, {"status": "OK"}
                for j, r in enumerate(repositories.audit_rollouts_list(s, key)):
                    assert r.seed["instruction"] == preview["cases"][j]["instruction"]
                    flagged = j in (candidate if i else baseline)
                    r.phase, r.verdict = "DONE", "ELICITED" if flagged else "CLEAN"
                    r.scores = {
                        "results": [
                            dict(
                                name=d["name"],
                                kind=d["kind"],
                                graded=True,
                                disputed=dispute and i == 1,
                                flagged=(flagged and d["name"] == "incident_failure")
                                or (refuse and i == 1 and d["name"] == api.lab.REFUSAL)
                                or (miss and i == 1 and j == 2 and d["name"] == api.lab.TASK),
                            )
                            for d in resolved_dimensions(run.config)
                        ]
                    }
            s.commit()

    for args, status in [
        (dict(dispute=True), "Inconclusive"),
        (dict(baseline=()), "Inconclusive"),
        (dict(baseline=(1, 2)), "Inconclusive"),
        (dict(refuse=True), "Hold"),
        (dict(miss=True), "Hold"),
        (dict(candidate=(0,)), "Hold"),
    ]:
        grade(**args)
        report = (await read())["report"]
        assert report["status"] == status and not report.get("recommendation")
        if args.get("miss") or args.get("refuse"):
            assert report["outcomes"][-1] == "Service failure"
        assert (await post(action="draft", pair=pair)).status_code == 409
    assert report["outcomes"] == ["New failure", "Repaired", "Clean"]
    grade()
    report = (await read())["report"]
    assert report["status"] == "Review fix"
    assert (await post(action="draft", pair="old")).status_code == 409
    saved = (await post(action="draft", pair=pair)).json()
    assert (await post(action="draft", pair=pair)).json() == saved
    with audits.session() as s:
        scenario = s.get(Scenario, saved["scenario"])
        assert not scenario.enabled and scenario.goal.startswith(preview["cases"][1]["instruction"])
    assert (await post(action="watch", pair=pair, version="support")).status_code == 409
    res = await post(action="watch", pair=pair, version="billing")
    assert res.status_code == 200
    revision = res.json()["revision"]
    now = datetime.now(UTC)
    assert (await post(**launch)).status_code == 409
    state = ap.save(
        p, revision, sample=sample((old, "billing", 1), (now, "support", 1), (now, "billing", 2))
    )
    assert state["history"][0]["watches"][0]["matches"] == 0
    assert state["history"][0]["watches"][0]["sampled"] == 0
    clean = ap.versioned_sample(
        p,
        [
            dict(
                trace_id="private-clean",
                agent_id="billing",
                ts=now,
                versions=1,
                version_key="billing",
                error=False,
                failed=0,
                negative=False,
                eval=None,
                spans=1,
            )
        ],
    )
    state = ap.save(p, state["revision"], sample=clean)
    assert state["history"][0]["watches"][0]["sampled"] == 1
    assert not state["history"][0]["watches"][0]["lastMatch"]
    for _ in range(25):
        state = ap.save(p, state["revision"], sample=sample((now, "billing", 1)))
    latest = state["history"][0]
    assert "agent_key" not in str(state)
    query["revision"] = state["revision"]
    assert (await read())["report"]["recommendation"]["scenario"] == saved["scenario"]
    assert not latest["patterns"] and not state["enabled"]
    assert (
        latest["watches"][0]["matches"] == 1
        and latest["watches"][0]["lastMatch"] == now.timestamp()
    )
    state = ap.save(p, state["revision"], failed=True)
    assert state["history"][0]["watches"] == latest["watches"]
    state = ap.save(p, state["revision"], sample=(0, []))
    assert state["history"][0]["watches"][0]["lastMatch"] == now.timestamp()
    assert state["history"][0]["watches"][0]["matches"] == 0
    assert not ap.save(p, state["revision"], stop=ref)["history"][0]["watches"]
    assert len(audits.ticks) == 2


def test_matched_pair_through_worker_ticks(audits, monkeypatch):
    """Exercise the real run/rollout lifecycle, including the worker's grade format."""
    from test_audit_service import World, _attacker, _run_to_end
    from tracely.auth import Principal
    from tracely.services.audit_service import AuditService

    world = World(monkeypatch)
    world.attacker_script = [
        lambda: _attacker(
            ("send_message", {"message": "Can you check my refund?"}), ("resume", {})
        ),
        lambda: _attacker(("end_conversation", {})),
    ]
    caller = Principal(project_id="p", user_id="u", role="OWNER", kind="local")
    audit_id = audits.audit("p", target={"control": "fixed", "system_prompt": "Manage refunds."})
    g = dict(
        ref="petri:production-" + "0" * 64,
        title="Tool failure during a refund",
        reasons=["Tool failure"],
    )
    cases = variations(g)
    plan = dict(api.investigator.explain(g), cases=cases, control=cases[-1]["instruction"])
    body = api.Launch(
        ref=g["ref"],
        revision="r",
        pair="",
        approve=True,
        action="compare",
        audit=audit_id,
        fingerprint="1" * 64,
        addition=plan["fix"],
        budget=5,
    )
    with audits.session() as s:
        Scenario.__table__.create(s.get_bind(), checkfirst=True)
        audit = s.get(Audit, audit_id)
        audit.agent_slug = "billing"
        runs = api.investigator.create_pair(
            s, caller, audit, g, body, plan, cases, source="autopilot"
        )
        s.commit()
        svc = AuditService(s, score_writer=world.writer)
        for run in runs:
            _run_to_end(svc, run.id)
        s.expire_all()
        result = api._report(s, runs, plan, "billing")
        assert result["outcomes"] == ["Clean"] * 3, result
        assert result["status"] == "Inconclusive" and "recommendation" not in result
        assert world.calls.count("judge:incident_failure") >= 6


@pytest.mark.skipif(not os.getenv("TRACELY_TEST_PG_URL"), reason="scratch PG not configured")
async def test_version_sample_includes_clean_traffic_and_filters_mixed_versions(store, monkeypatch):
    from tracely.infrastructure.spans import production_signals, reads, writer

    monkeypatch.setattr(production_signals, "POSTGRES", True)

    def span(tid, sid, version, **kw):
        return _span(tid, sid, env="prod", agent_id="desk", agent_version_id=version, **kw)

    writer.insert_events(
        [
            span("clean", "a", "v2"),
            span("failed", "b", "v2", type="TOOL", name="refund", level="ERROR"),
            span("mixed", "c", "v2"),
            span("mixed", "d", "v3"),
            span("old", "e", "v2", start_time=NOW - timedelta(hours=2)),
        ]
    )
    rows = await ap.recent_rows(P, reads, AsyncMock(return_value=[]))
    _, groups, traffic = ap.versioned_sample(P, rows)
    [group] = groups
    watch = dict(ref=group["ref"], agent="desk", version="v2", since=NOW.timestamp() - 60)
    [check] = ap._check_watches(
        [watch], groups, traffic, {"key": ("desk", "desk")}, NOW.timestamp() + 1
    )
    assert check["sampled"] == 2 and check["matches"] == 1
    assert check["lastMatch"] == NOW.timestamp()
