"""Regression tests for stable issue identity and the boundaries of automatic grouping."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from tracely.domain.failure.clustering import ClusterEngine
from tracely.domain.failure.signature import FailureSignature, medoid
from tracely.domain.failure.triage import divergence, metrics, steps
from tracely.infrastructure.db import issues as db
from tracely.infrastructure.db.fixes import FixProposal
from tracely.infrastructure.db.models import (
    Agent,
    AgentVersion,
    ClusterMember,
    EvaluationCase,
    FailureCluster,
    GateCase,
    GateRun,
)
from tracely.services import issue_service
from tracely.services.failure_intel_service import FailureIntelService
from tracely.services.structural_clustering_service import StructuralClusteringService


@pytest.fixture
def session(monkeypatch):
    engine = create_engine("sqlite://")
    for table in (Agent, AgentVersion, FailureCluster, ClusterMember, EvaluationCase, GateRun, GateCase, FixProposal):
        table.__table__.create(engine)
    monkeypatch.setattr(StructuralClusteringService, "_notify_new_cluster", lambda *_: None)
    with Session(engine) as s:
        yield s


def fail(s, tid, tool="issue_refund", code=401, when=None, env="prod"):
    result = SimpleNamespace(name="outcome", comment=f"HTTP {code} for order {tid}")
    return StructuralClusteringService(s).cluster_failure(
        "p",
        "a",
        tid,
        [result],
        [
            dict(
                type="TOOL",
                name=tool,
                status_message=result.comment,
                level="ERROR",
                start_time=when or datetime.now(timezone.utc),
                env=env,
            )
        ],
    )


def test_status_tool_and_volatile_ids(session):
    cid = fail(session, "192")
    assert fail(session, "648") == cid
    assert len({cid, fail(session, "301", code=503), fail(session, "887", "lookup_order")}) == 3
    assert session.get(FailureCluster, cid).count == 2


def test_best_match_over_recency(session):
    sig = FailureSignature.compute(
        [SimpleNamespace(name="test", comment="delivery address rejected invalid postcode")], []
    )
    for key, reason in [
        ("strong", "delivery address rejected invalid postcode field"),
        ("weak", "delivery address rejected"),
    ]:
        session.add(
            FailureCluster(
                id=key,
                project_id="p",
                agent_id="a",
                cluster_key=key,
                signature="test ## " + reason,
                last_seen_at=datetime.now(timezone.utc),
            )
        )
    assert StructuralClusteringService(session)._find_similar("p", "a", sig).id == "strong"


def test_small_batch_and_medoid():
    assert ClusterEngine().labels_for([[1, 0], [0, 1], [-1, 0]]) == [-1] * 3
    assert medoid({"a": "timeout", "b": "refund timeout", "c": "refund"}) == "b"


def test_only_fresh_production_regresses(session):
    cid = fail(session, "1")
    db.edit(session, "p", cid, "resolve")
    session.commit()
    old = datetime.now(timezone.utc) - timedelta(days=1)
    for tid, ts, env in [("1", None, "prod"), ("2", old, "prod"), ("3", None, "ci")]:
        assert fail(session, tid, when=ts, env=env) == cid
        assert session.get(FailureCluster, cid).status == "RESOLVED"
    fail(session, "4")
    c = session.get(FailureCluster, cid)
    assert c.status == "OPEN" and c.triage["regressed"] and c.count == 4
    db.edit(session, "p", cid, "ignore")
    session.commit()
    assert fail(session, "5") == cid
    assert c.status == "IGNORED"


def test_split_move_merge_and_project_isolation(session):
    a = fail(session, "1")
    fail(session, "2")
    fail(session, "3")
    b = db.edit(session, "p", a, "split", "Manual boundary", ["2"])
    session.commit()
    assert fail(session, "2") == b
    with pytest.raises(LookupError):
        db.edit(session, "other", a, "resolve")
    with pytest.raises(ValueError):
        db.edit(session, "p", a, "move", b, ["not-a-member"])
    db.edit(session, "p", a, "move", b, ["3"])
    session.commit()
    assert fail(session, "3") == b
    assert session.get(FailureCluster, b).count == 2
    db.edit(session, "p", a, "merge", b)
    session.commit()
    assert fail(session, "4") == b
    assert session.get(FailureCluster, a).triage["redirect"] == b
    assert session.get(FailureCluster, b).count == 4
    assert sum(m.is_medoid for m in db.memberships(session, "p")) == 1


def test_analysis_cannot_erase_curation_or_fabricate_activity(session):
    cid = fail(session, "1")
    fail(session, "2")
    db.edit(session, "p", cid, "rename", "Provider declined refunds")
    db.edit(session, "p", cid, "resolve")
    session.commit()
    c = session.get(FailureCluster, cid)
    dates = c.first_seen_at, c.last_seen_at
    svc = FailureIntelService.__new__(FailureIntelService)
    group = SimpleNamespace(member_cluster_indices=[0], title="AI title", description="Evidence")
    analysis = SimpleNamespace(
        trace_summaries=[], severity="high", taxonomy="billing", proposed_fix="Check scopes"
    )
    for _ in range(2):
        svc._replace_with_issues(session, "p", "a", [(analysis, ["2", "1"])], [group])
    assert c.status == "RESOLVED" and c.label == "Provider declined refunds"
    assert c.severity == "high" and (c.first_seen_at, c.last_seen_at) == dates
    assert len(list(session.scalars(select(FailureCluster)))) == 1


def test_reach_and_growth_use_distinct_production_conversations():
    now = datetime.now(timezone.utc)
    rows = [
        dict(ts=now - timedelta(hours=h), uid=u, env=e, thread_id=th)
        for h, u, e, th in [
            (1, "customer", "prod", "c"),
            (2, "customer", "prod", "c"),
            (3, "", "ci", "replay"),
            (25, "customer", "prod", "c"),
        ]
    ]
    stats = metrics(rows, 10, now, 7, "high", None)
    assert stats["today"] == 3 and stats["prior"] == 1 and stats["trending"]
    assert stats["users"] == 1 and stats["reach"] == 0.1 and sum(stats["buckets"]) == 4
    assert metrics(rows, 0, now, 7, "", None)["reach"] is None


def test_comparison_detects_same_call_different_outcome():
    same = dict(type="TOOL", name="refund")
    assert divergence(steps([same, {**same, "level": "ERROR"}]), steps([same, same])) == 1


def test_case_batch_is_scoped_deduplicated_and_shows_latest_gate(session, monkeypatch):
    cid = fail(session, "1")
    fail(session, "2")
    calls = []

    def promote(self, project, tid, **kwargs):
        calls.append(tid)
        self.session.merge(
            EvaluationCase(
                id=tid, input_digest=tid, project_id=project, agent_id="a", source_trace_id=tid
            )
        )
        self.session.commit()
        return SimpleNamespace(id=tid)

    monkeypatch.setattr(issue_service.RegressionService, "promote_trace", promote)
    with pytest.raises(ValueError):
        issue_service.cover(session, "p", cid, ["1", "other"])
    assert not calls
    issue_service.cover(session, "p", cid, ["1", "2", "2"])
    assert calls == ["1", "2"]
    for i, v in enumerate(["FAIL", "PASS"]):
        session.add(
            GateRun(
                id=str(i),
                project_id="p",
                agent_id="a",
                created_at=datetime.now(timezone.utc) + timedelta(seconds=i),
            )
        )
        session.add(GateCase(id=str(i), gate_run_id=str(i), evaluation_case_id="1", verdict=v))
    session.commit()
    ids = db.case_ids(session.get(FailureCluster, cid))
    assert ids == {"1", "2"}
    assert {c["id"]: c["verdict"] for c in db.cases(session, "p", ids)} == {"1": "PASS", "2": None}


def test_analysis_repairs_old_mixed_http_errors_and_preserves_largest_url(session):
    cid = fail(session, "101")
    fail(session, "102")
    fail(session, "103")
    for member in db.memberships(session, "p"):
        member.evidence = None
    session.commit()
    svc = FailureIntelService.__new__(FailureIntelService)
    svc.signatures = {
        t: FailureSignature.compute([SimpleNamespace(name="outcome", comment="HTTP " + code)], [])
        for t, code in [("101", "401"), ("102", "401"), ("103", "503")]
    }
    svc.times = {t: datetime.now(timezone.utc) for t in svc.signatures}
    svc._repair_legacy(session, "p", "a", list(svc.signatures))
    assert db.lookup(session, "p", "101", "a").id == cid
    assert db.lookup(session, "p", "102", "a").id == cid
    assert db.lookup(session, "p", "103", "a").id != cid
    assert session.get(FailureCluster, cid).count == 2


def test_semantic_label_cannot_merge_conflicting_mechanisms(session, monkeypatch):
    from tracely.services import failure_intel_service as fi

    svc = FailureIntelService.__new__(FailureIntelService)
    svc.cluster_engine = SimpleNamespace(labels_for=lambda _: [0] * 4)
    svc.signatures = {}
    svc.times = {}
    items = []
    for index, code in enumerate([401, 401, 503, 503]):
        tid = str(index)
        fail(session, tid, code=code)
        svc.signatures[tid] = FailureSignature.compute(
            [SimpleNamespace(name="error", comment=f"HTTP {code}")], []
        )
        svc.times[tid] = datetime.now(timezone.utc)
        items.append((tid, str(code), str(code)))
    monkeypatch.setattr(svc, "_embed_with_cache", lambda *args: {t: [1.0, 0.0] for t, _, _ in items})

    def analyze(text):
        assert ("401" in text) != ("503" in text)
        return fi.agents.ClusterAnalysis(
            title="Upstream",
            taxonomy="tool",
            severity="medium",
            description="Observed",
            proposed_fix="Investigate",
        )

    monkeypatch.setattr(fi.agents, "analyze_cluster", analyze)
    assert svc._rebuild_agent(session, "p", "a", items) == 2
    assert sorted(c.count for c in session.scalars(select(FailureCluster))) == [2, 2]


def test_path_and_reason_phrase_are_evidence():
    fail_reason = [
        SimpleNamespace(name="tracely.tool.success", comment="upstream request for tool failed")
    ]
    a, b = [
        FailureSignature.compute(fail_reason, [dict(type="TOOL", name=tool)])
        for tool in ("refund", "lookup")
    ]
    assert not a.matches(b.signature, 0.5)
    a, b = [
        FailureSignature.compute([SimpleNamespace(name="outcome", comment=reason)], [])
        for reason in ("401 Unauthorized", "403 Forbidden")
    ]
    assert not a.matches(b.signature, 0.5)


def test_filter_menus_keep_alternatives(session, monkeypatch):
    now = datetime.now(timezone.utc)
    runs = []
    for a, model in [("a", "m1"), ("b", "m2"), ("quiet", None)]:
        session.add(Agent(id=a, project_id="p", slug=a))
        session.add(AgentVersion(id="v" + a, agent_id=a, config_hash="v1"))
        session.add(FailureCluster(id="c" + a, project_id="p", agent_id=a, cluster_key=a, first_seen_at=now))
        session.add(ClusterMember(cluster_id="c" + a, trace_id="t" + a))
        if model:
            runs.append(
                dict(trace_id="t" + a, agent_id=a, env="prod", thread_id=a, ts=now, uid="",
                     models=[model], versions=["v" + a])
            )  # fmt: skip
    session.commit()

    def population(_p, ids, _lo, _hi, model="", version=""):
        return [
            dict(r)
            for r in runs
            if r["trace_id"] in ids and model in ("", *r["models"]) and version in ("", *r["versions"])
        ], {}

    monkeypatch.setattr(issue_service.events, "population", population)
    monkeypatch.setattr(issue_service.db, "owners", lambda *_: {})

    def view(agent="", model="", version=""):
        return issue_service.inbox(
            session, "p", 30, agent, "", model, version, "", 1, "all", "priority", False, 0, 25
        )

    everything = view()
    assert everything["agents"] == {"a": "a", "b": "b"}
    assert everything["versions"] == {"va": "v1 · a", "vb": "v1 · b"}
    picked = view(model="m1")
    assert [i["id"] for i in picked["items"]] == ["ca"]
    assert picked["models"] == ["m1", "m2"] and picked["agents"] == everything["agents"]
    assert [i["id"] for i in view(version="vb")["items"]] == ["cb"]
    one = view(agent="b")
    assert [i["id"] for i in one["items"]] == ["cb"]
    assert one["models"] == ["m2"] and one["versions"] == {"vb": "v1"}
    assert one["agents"] == everything["agents"]
