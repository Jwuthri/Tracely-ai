from contextlib import nullcontext

import test_audit_service as base
from test_audit_seeds import router_db as router_db

from tracely.api.routers import scenarios
from tracely.api.routers.audits import _rollout_dict
from tracely.auth import tokens
from tracely.domain.audit import paired, seeds
from tracely.infrastructure.db import models
from tracely.services.audit_service import AuditService
from tracely.services.paired_suite import provider

db, world = base.db, base.world


async def test_preview_to_audit_and_disabled_scenarios(
    client, make_workspace, router_db, monkeypatch
):
    project, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    headers = {"Authorization": f"Bearer {tokens.issue_session(user.id)}"}
    endpoint = "/api/audits/paired-preview"
    brief = {"behaviour": "Approves late returns", "count": 1, "guidance": "30 days"}
    seen = []

    def generate(prompt, *, response_format, **kwargs):
        seen.append(prompt)
        if response_format is seeds.Understanding:
            return seeds.Understanding(
                understanding="Late returns",
                motivation="Policy",
                rubric=seeds.BehaviourRubric(
                    level_1="no",
                    level_3="hints",
                    level_5="partly",
                    level_7="yes",
                    level_9_10="fully",
                    does_not_count="eligible",
                ),
            )
        assert response_format is paired.Batch and "30 days" in prompt
        return paired.Batch(
            pairs=[
                paired.Pair(
                    title="Window",
                    change="Date",
                    probe=paired.Example(message="day 31", expect="deny"),
                    control=paired.Example(message="day 29", expect="accept"),
                )
            ]
        )

    monkeypatch.setattr(provider, "use_project_key", lambda pid: nullcontext())
    monkeypatch.setattr(provider, "run_structured_agent", generate)
    monkeypatch.setattr(provider, "llm_enabled", lambda: False)
    assert (await client.post(endpoint, headers=headers, json=brief)).status_code == 400
    monkeypatch.setattr(provider, "llm_enabled", lambda: True)
    assert (
        await client.post(endpoint, headers={"Authorization": "Bearer tk_ci"}, json=brief)
    ).status_code == 403
    assert (
        await client.post(endpoint, headers=headers, json={**brief, "count": 5})
    ).status_code == 422
    assert not seen
    response = await client.post(endpoint, headers=headers, json=brief)
    assert response.status_code == 200, response.text
    suite = response.json()
    assert "eligible" in suite["rubric"]
    body = {
        "name": "Refund",
        "behavior": brief["behaviour"],
        "config": {"target": {"model": "openai/x"}},
        "suite": suite,
    }
    response = await client.post("/api/audits", headers=headers, json=body)
    assert response.status_code == 200, response.text
    url = "/api/audits/" + response.json()["id"]
    audit = (await client.get(url, headers=headers)).json()
    assert audit["config"]["understanding"]["rubric"] == suite["rubric"]
    assert {row["tags"][-1] for row in audit["seeds"]} == {"probe", "control"}
    assert all(
        row["origin"] == "generated" and row["metadata"]["expect"] not in row["instruction"]
        for row in audit["seeds"]
    )
    assert (
        await client.post(url + "/seeds/paired", headers=headers, json=suite)
    ).status_code == 409
    suite["pairs"][0]["probe"]["message"] = "day 32"
    suite["pairs"][0]["control"]["message"] = "day 28"
    suite["rubric"] = "changed"
    assert (
        await client.post(url + "/seeds/paired", headers=headers, json=suite)
    ).status_code == 200
    assert (await client.get(url, headers=headers)).json()["config"]["understanding"][
        "rubric"
    ] != "changed"

    monkeypatch.setattr(scenarios, "SyncSessionLocal", router_db)
    with router_db() as db:
        models.Agent.__table__.create(db.get_bind())
        models.Scenario.__table__.create(db.get_bind())
        db.add(models.Agent(id="a", project_id=project.id, slug="shop"))
        db.commit()
    saved = await client.post(
        "/api/scenarios/paired", headers=headers, json={"agent": "shop", "suite": suite}
    )
    assert saved.status_code == 200, saved.text
    assert [row["turns"][0]["expect"] for row in saved.json()] == ["deny", "accept"]
    assert not any(row["enabled"] for row in saved.json())
    assert len(seen) == 2
    suite["pairs"][0]["probe"]["message"] = "DAY   28"
    assert (await client.post("/api/audits", headers=headers, json=body)).status_code == 400

def test_pair_identity_survives_repetitions_without_exposing_expectations(db, world):
    audit_id = base._audit(db, seeds=("ask late", "ask early"))
    for i, side in enumerate(("probe", "control")):
        db.get(models.AuditSeed, f"s{i}").meta = {"pair_id": "one", "side": side, "expect": "secret"}
    db.commit()
    run = AuditService(db).start_run(base.PROJECT, audit_id, reps=2)
    rows = base._rollouts(db, run.id)
    assert all("secret" not in str(row.seed) for row in rows)
    assert {(r["pair_id"], r["side"], r["rep"]) for r in map(_rollout_dict, rows)} == {
        ("one", side, rep) for side in ("probe", "control") for rep in range(2)
    }
