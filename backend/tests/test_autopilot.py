from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from tracely.infrastructure.db.models import Agent, Scenario
from tracely.services import autopilot as ap
from tracely.services.production_patterns import candidates


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://")
    for table in (Agent, Scenario, ap.Autopilot):
        table.__table__.create(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(ap, "SyncSessionLocal", factory)
    with factory() as s:
        s.add(Agent(project_id="p", slug="agent", id="a"))
        s.commit()
    return factory


def sample(count):
    rows = [
        dict(
            agent_id="a",
            trace_id=f"private-{i}",
            tools=1,
            failed=0,
            error=False,
            negative=True,
            eval="FAIL",
            spans=2,
            versions=1,
        )
        for i in range(count)
    ]
    return count, candidates("p", rows)


def test_bounded_scan_approval_and_recurrence(db):
    initial = ap.save("p", "", sample=sample(1))
    assert initial["history"][0]["patterns"] == []
    result = ap.save("p", initial["revision"], sample=sample(2))
    [item] = result["history"][0]["patterns"]
    assert "private" not in str(result)
    assert item["after"] == 3 and item["before"] == 1
    assert not item.get("scenario") and not item["recurring"]
    assert not ap.read("other")["history"]
    with pytest.raises(ap.Stale):
        ap.save("p", initial["revision"], approve=item["ref"])
    changed = ap.save("p", result["revision"], approve=item["ref"])
    approved = changed["history"][0]["patterns"][0]
    with db() as s:
        scenario = s.get(Scenario, approved["scenario"])
        assert scenario.agent_id == "a" and not scenario.enabled
    with pytest.raises(ap.Stale):
        ap.save("p", changed["revision"], approve=item["ref"])
    for i in range(28):
        changed = ap.save("p", changed["revision"], sample=sample(3))
        latest = changed["history"][0]["patterns"][0]
        assert (
            latest["fresh"] == int(i == 0)
            and latest["recurring"] == (i == 0)
            and latest["scenario"] == scenario.id
        )
    assert len(changed["history"]) == 24


@pytest.mark.asyncio
async def test_schedule_pause_and_failed_scan(db, monkeypatch):
    scan = AsyncMock(return_value=sample(2))
    monkeypatch.setattr(ap, "scan", scan)
    assert not ap.due()
    enabled = ap.save("p", "", enabled=True, budget=1)
    assert ap.due() == [("p", enabled["revision"])]
    await ap.scheduled_scan(*ap.due()[0])
    assert not ap.due() and ap.read("p")["history"][0]["scheduled"]
    ap.save("p", ap.read("p")["revision"], enabled=True)
    stale = ap.due()[0]
    ap.save(*stale, enabled=False)
    with pytest.raises(ap.Stale):
        await ap.scheduled_scan(*stale)
    assert not ap.due()
    ap.save("p", ap.read("p")["revision"], enabled=True)
    scan.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        await ap.scheduled_scan(*ap.due()[0])
    assert ap.read("p")["history"][0]["failed"] and not ap.due()


@pytest.mark.parametrize(
    "reason",
    [
        "Tool failure",
        "Runtime error",
        "Failed evaluation",
        "Negative feedback",
        "Unusually long trace",
    ],
)
def test_policy_effect(reason):
    assert not all(ap.probe(reason, False)[2])
    assert all(ap.probe(reason, True)[2])


async def test_admin_only_routes(client, make_workspace, tmp_path, monkeypatch):
    from tracely.auth import tokens
    from test_audit_runs_api import _bearer

    owner, user, _ = await make_workspace("auto", "tk_auto", "owner@example.org")
    _, member, _ = await make_workspace("reader", "tk_read", "reader@example.org", role="MEMBER")
    headers = _bearer(tokens.issue_session(user.id))
    other = _bearer(tokens.issue_session(member.id))
    engine = create_engine(f"sqlite:///{tmp_path}/autopilot.db")
    for cls in (Agent, Scenario, ap.Autopilot):
        cls.__table__.create(engine)
    factory = sessionmaker(engine)
    monkeypatch.setattr(ap, "SyncSessionLocal", factory)
    with factory() as s:
        s.add(Agent(id="a", slug="shop", project_id=owner.id))
        s.commit()
    _, groups = sample(3)
    groups[0]["agent_key"] = ap.digest(owner.id, "a")
    monkeypatch.setattr(ap, "scan", AsyncMock(return_value=(3, groups)))
    url = "/api/autopilot"
    payload = dict(action="scan", revision="", budget=2, confirm=True)
    for h in (_bearer("tk_auto"), other):
        assert (await client.post(url, headers=h, json=payload)).status_code == 403
    for patch in (dict(confirm=False), dict(budget=11), dict(action="approve")):
        assert (
            await client.post(url, headers=headers, json={**payload, **patch})
        ).status_code == 422
    result = await client.post(url, headers=headers, json=payload)
    assert result.status_code == 200 and result.json()["admin"]
    assert not (await client.get(url, headers=other)).json()["history"]
    record = result.json()
    ref = record["history"][0]["patterns"][0]["ref"]
    confirm = dict(action="confirm", revision=record["revision"], ref=ref, confirm=True)
    assert (await client.post(url, headers=other, json=confirm)).status_code == 403
    feedback = await client.post(url, headers=headers, json=confirm)
    assert feedback.status_code == 200
    assert feedback.json()["history"][0]["patterns"][0]["confirmed"]
    assert (await client.post(url, headers=headers, json=confirm)).status_code == 409
    approval = dict(action="approve", revision=feedback.json()["revision"], ref=ref, confirm=True)
    saved = await client.post(url, headers=headers, json=approval)
    assert saved.status_code == 200 and saved.json()["history"][0]["patterns"][0]["scenario"]
    assert (await client.post(url, headers=headers, json=approval)).status_code == 409


def test_scheduler_and_budget(db, monkeypatch):
    from tracely.workers.tasks import autopilot_task, celery_app

    assert celery_app.conf.beat_schedule["tracely.petri_autopilot"]["schedule"] == 300
    _, groups = sample(2)
    extra = {**groups[0], "ref": "alt", "trace_ids": ["a", "b", "c"]}
    ap.save("p", "", enabled=True, budget=1)
    monkeypatch.setattr(ap, "scan", AsyncMock(return_value=(5, [*groups, extra])))
    assert autopilot_task.run() == {"completed": 1}
    assert autopilot_task.run() == {"completed": 0}
    [item] = ap.read("p")["history"][0]["patterns"]
    assert item["count"] == 3


def test_dispose_worker_clickhouse_client_on_failed_scan(monkeypatch):
    from tracely.infrastructure import spans
    from tracely.infrastructure.clickhouse import client
    from tracely.workers.tasks import _run_async

    close = AsyncMock()
    monkeypatch.setattr(spans, "POSTGRES", False)
    monkeypatch.setattr(client, "close_async_client", close)
    with pytest.raises(TimeoutError):
        _run_async(AsyncMock(side_effect=TimeoutError())())
    close.assert_awaited_once()


def test_version_recurrence_uses_new_matching_traces_for_this_agent_only(db):
    ap.AgentVersion.__table__.create(db.kw["bind"])
    with db() as s:
        s.add(ap.Agent(id="b", slug="else", project_id="p"))
        for key, agent in [("secret-a", "a"), ("secret-b", "b")]:
            s.add(ap.AgentVersion(id=key, agent_id=agent, config_hash="hash", label="v43"))
        s.commit()
    rows = [
        dict(
            agent_id="a",
            trace_id=f"trace-{i}",
            tools=1,
            failed=1,
            error=True,
            negative=False,
            eval="FAIL",
            spans=2,
            versions=2 if i == 3 else 1,
            version_key="secret-b" if i == 4 else "secret-a",
        )
        for i in range(5)
    ]

    def record(n, revision):
        groups = candidates("p", rows[:n], attach_versions=True)
        return ap.save("p", revision, sample=(n, groups))

    original = record(2, "")
    updated = record(5, original["revision"])
    assert updated["history"][0]["patterns"][0]["newVersions"] == {"v43": 1}
    assert "secret-a" not in str(updated) and "trace-0" not in str(updated)
    assert record(5, updated["revision"])["history"][0]["patterns"][0]["newVersions"] == {}


@pytest.mark.parametrize("reason", ["Tool failure", "Failed evaluation", "Unusually long trace"])
def test_evolution_explores_distinct_combinations_and_respects_window(db, reason):
    count, groups = sample(2)
    groups[0]["reasons"] = [reason]
    revision = ""
    points = []
    for i in range(26):
        state = ap.save("p", revision, sample=(count, groups))
        revision = state["revision"]
        item = state["history"][0]["patterns"][0]
        variants = item["variants"]
        assert len(variants) <= 2
        assert all(v["after"] for v in variants)
        if i == 0:
            assert [v["before"] for v in variants] == [False, True]
        if i == 1:
            # Keep one axis of the failed variant and change the other by one.
            assert [v["point"] for v in variants] == [[0, 1], [1, 0]]
        if i < 24:
            points.extend(tuple(v["point"]) for v in variants)
        assert item["covered"] == min((i + 1) * 2, 9)
        assert bool(item["nextVariant"]) == (i < 4)
        assert not item["recurring"]
    assert len(points) == len(set(points)) == 9


def test_prioritize_confirmed_recurrence_then_explore_new_evidence(db):
    initial = ap.save("p", "", sample=sample(2))
    ref = initial["history"][0]["patterns"][0]["ref"]
    with pytest.raises(ap.Stale):
        ap.save("p", initial["revision"], feedback=("missing", True))
    reviewed = ap.save("p", initial["revision"], feedback=(ref, True))
    with pytest.raises(ap.Stale):
        ap.save("p", initial["revision"], feedback=(ref, False))
    _, groups = sample(3)
    extra = {**groups[0], "ref": "alt", "trace_ids": ["a", "b", "c", "d"]}
    combined = (7, [extra, *groups])
    result = ap.save("p", reviewed["revision"], sample=combined, budget=1)
    [item] = result["history"][0]["patterns"]
    assert result["history"][0]["deferred"] == 1
    assert item["ref"] == ref and item["confirmed"] and item["recurring"]
    withdrawn = ap.save("p", result["revision"], feedback=(ref, False))
    groups[0]["trace_ids"].append("fresh")
    result = ap.save("p", withdrawn["revision"], sample=combined)
    [item] = result["history"][0]["patterns"]
    assert item["ref"] == "alt" and not item["confirmed"]
    assert not ap.save("p", result["revision"], sample=sample(5))["history"][0]["patterns"][0][
        "confirmed"
    ]
