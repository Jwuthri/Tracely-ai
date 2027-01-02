"""A bare judge label ("incorrect (confidence 0.91)") says THAT an answer was wrong, not why, so
ingest files every wrong answer under one issue. Analysis separates the topics; these tests pin
that, and everything it must leave alone."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from tracely.domain.failure.clustering import ClusterEngine
from tracely.domain.failure.signature import FailureSignature, is_bare_verdict
from tracely.infrastructure.db import issues as db
from tracely.infrastructure.db.fixes import FixProposal
from tracely.infrastructure.db.models import Agent, AgentVersion, ClusterMember, FailureCluster
from tracely.services import failure_intel_service as fi
from tracely.services.structural_clustering_service import StructuralClusteringService

TOPICS = ["refund window", "email change", "shipping cost"]


class Project:
    """One agent's failures: `add` is ingest, `analyze` is the Analyze button."""

    def __init__(self, session, monkeypatch):
        self.s = session
        self.items, self.vec, self.topic, self.analysed = [], {}, {}, []
        self.rng = np.random.default_rng(0)
        self.signatures, self.times = {}, {}
        self.alerts = []
        monkeypatch.setattr(
            StructuralClusteringService,
            "_notify_new_cluster",
            lambda _, c: self.alerts.append(c.id),
        )
        monkeypatch.setattr(fi.agents, "analyze_cluster", self._analyze)

    def _analyze(self, text):
        self.analysed.append(text)
        topic = max(TOPICS, key=text.count)
        return fi.agents.ClusterAnalysis(
            title=topic,
            description=topic,
            severity="high",
            taxonomy="answer",
            proposed_fix="fix " + topic,
        )

    def add(self, topic, n, comment="incorrect (confidence 0.{i})", ingest=True, when=None, **span):
        out = []
        for _ in range(n):
            i = len(self.items)
            tid = f"t{i:03}"
            when_ = when or datetime.now(timezone.utc)
            spans = [
                dict(type="AGENT", name="bot", span_id="r", output=TOPICS[topic], start_time=when_),
                dict(type="TOOL", name="search_kb", span_id="t", **span),
            ]
            reason = [SimpleNamespace(name="tracely.run.quality", comment=comment.format(i=60 + i))]
            if ingest:
                StructuralClusteringService(self.s).cluster_failure("p", "a", tid, reason, spans)
            v = np.zeros(8)
            v[topic] = 1
            self.vec[tid] = (v + self.rng.normal(0, 0.05, 8)).tolist()
            self.signatures[tid] = FailureSignature.compute(reason, spans)
            self.times[tid] = when_
            self.topic[tid] = topic
            self.items.append((tid, TOPICS[topic], TOPICS[topic]))
            out.append(tid)
        return out

    def analyze(self, items=None):
        svc = fi.FailureIntelService.__new__(fi.FailureIntelService)
        svc.cluster_engine = ClusterEngine(min_cluster_size=2, umap_min_n=50)
        svc.signatures, svc.times = self.signatures, self.times
        svc._embed_with_cache = lambda *_: self.vec
        svc._rebuild_agent(self.s, "p", "a", items or self.items)
        return self.state()

    def state(self):
        """{issue id: (label, fix, count, members)} for every live issue."""
        self.s.expire_all()
        members = {}
        for m in db.memberships(self.s, "p"):
            members.setdefault(m.cluster_id, set()).add(m.trace_id)
        return {
            c.id: (c.label, c.proposed_fix, c.count, frozenset(members.get(c.id, ())))
            for c in self.s.scalars(select(FailureCluster))
            if c.status != "MERGED"
        }

    def issue(self, tid):
        return db.lookup(self.s, "p", tid, "a")


@pytest.fixture
def project(monkeypatch):
    engine = create_engine("sqlite://")
    for table in (Agent, AgentVersion, FailureCluster, ClusterMember, FixProposal):
        table.__table__.create(engine)
    with Session(engine) as s:
        yield Project(s, monkeypatch)


def counts(state):
    return sorted((label, fix, n) for label, fix, n, _ in state.values())


SPLIT = [("email change", "fix email change", 8), ("refund window", "fix refund window", 12)]


def test_unrelated_wrong_answers_become_separate_issues(project):
    refunds, emails = project.add(0, 12), project.add(1, 8)
    (original,) = project.state()
    after = project.analyze()
    assert counts(after) == SPLIT
    assert after[original][3] == set(refunds)  # the largest group keeps the URL
    assert project.issue(emails[0]).id != original
    assert len(project.analysed) == 2  # no diagnosis is paid for and thrown away


def test_failures_from_before_online_grouping_are_separated_too(project):
    project.add(0, 12, ingest=False)
    project.add(1, 8, ingest=False)
    assert counts(project.analyze()) == SPLIT
    assert project.alerts == []


def test_rerun_changes_nothing(project):
    project.add(0, 12)
    project.add(1, 8)
    first = project.analyze()
    triage = {c.id: c.triage for c in project.s.scalars(select(FailureCluster))}
    assert project.analyze(project.items[::-1]) == first  # nor does the order the feed arrives in
    assert {c.id: c.triage for c in project.s.scalars(select(FailureCluster))} == triage
    assert len(project.alerts) == 1  # ingest's own, for the original issue


def test_new_failures_reach_their_issue_at_the_next_analysis(project):
    project.add(0, 12)
    project.add(1, 8)
    before = project.analyze()
    original = project.issue("t000").id
    late = project.add(1, 1) + project.add(1, 14) + project.add(0, 1)
    assert {project.issue(t).id for t in late} == {original}  # ingest cannot tell them apart
    after = project.analyze()
    assert set(after) == set(before) and len(project.alerts) == 1
    # The split-off issue is now the larger one; the original still keeps its own subject.
    assert sorted(n for *_, n, _ in after.values()) == [13, 23]
    assert after[original][0] == "refund window"
    assert project.analyze() == after


def test_a_new_topic_after_a_split_gets_its_own_issue(project):
    project.add(0, 12)
    project.add(1, 8)
    before = project.analyze()
    project.add(2, 20)
    after = project.analyze()
    assert counts(after) == [*SPLIT, ("shipping cost", "fix shipping cost", 20)]
    assert set(before) < set(after) and after[project.issue("t000").id][0] == "refund window"
    assert project.analyze() == after


def test_a_failure_moved_to_a_resolved_issue_reopens_it(project):
    project.add(0, 12)
    emails = project.add(1, 8)
    project.analyze()
    fixed = project.issue(emails[0]).id
    db.edit(project.s, "p", fixed, "resolve")
    project.s.commit()
    project.add(1, 1, when=datetime.now(timezone.utc) + timedelta(minutes=5))
    project.analyze()
    issue = project.s.get(FailureCluster, fixed)
    assert issue.status == "OPEN" and issue.triage["regressed"] and issue.count == 9


def test_one_subject_is_not_split(project):
    project.add(0, 20)
    assert counts(project.analyze()) == [("refund window", "fix refund window", 20)]


@pytest.mark.parametrize(
    "span",
    [
        dict(level="ERROR", status_message="HTTP 503 from upstream"),
        dict(level="ERROR", status_message="ValueError: bad payload"),
    ],
)
def test_structural_issues_stay_whole(project, span):
    project.add(0, 12, **span)
    project.add(1, 8, **span)
    (original,) = project.state()
    after = project.analyze()
    assert list(after) == [original] and after[original][2] == 20


def test_an_issue_with_a_written_reason_stays_whole(project):
    project.add(0, 12, comment="Response took too long for the configured limit")
    project.add(1, 8, comment="Response took too long for the configured limit")
    assert len(project.analyze()) == 1


@pytest.mark.parametrize(
    "action", ["split", "move", "merge", "assign", "confirm", "resolve", "ignore"]
)
def test_members_a_person_decided_about_never_move(project, monkeypatch, action):
    project.add(0, 12)
    project.add(1, 8)
    cid = project.issue("t000").id
    monkeypatch.setattr(db, "owners", lambda *_: {"u": "Ana"})
    if action in ("split", "move", "merge"):
        other = db.edit(project.s, "p", cid, "split", "Mine", ["t000", "t012"])
        if action == "move":
            db.edit(project.s, "p", cid, "move", other, ["t001", "t013"])
        elif action == "merge":
            db.edit(project.s, "p", other, "merge", cid)
    else:
        db.edit(project.s, "p", cid, action, {"assign": "u", "confirm": "Stale KB"}.get(action, ""))
    project.s.commit()
    before = {k: v[3] for k, v in project.state().items()}
    for _ in range(2):
        assert {k: v[3] for k, v in project.analyze().items()} == before


def test_a_persons_title_survives_the_split(project):
    project.add(0, 12)
    project.add(1, 8)
    cid = project.issue("t000").id
    db.edit(project.s, "p", cid, "rename", "Policy answers are wrong")
    project.s.commit()
    for _ in range(2):
        after = project.analyze()
        assert after[cid][0] == "Policy answers are wrong" and after[cid][2] == 12
        assert after[project.issue("t012").id][0] == "email change"


def test_matches_follow_a_persons_merge_of_a_split_issue(project):
    """Merge promises "all traces and future matches". A later email failure lands in the original
    issue, and must reach the issue the person merged the email one into."""
    project.add(0, 12)
    project.add(1, 8)
    project.analyze()
    mine = project.add(2, 1, level="ERROR", status_message="HTTP 503")[0]
    target = project.issue(mine).id
    db.edit(project.s, "p", project.issue("t012").id, "merge", target)
    project.s.commit()
    late = project.add(1, 1)[0]
    project.analyze()
    assert project.issue(late).id == target
    assert project.s.get(FailureCluster, target).triage["curated"]


def test_without_a_key_analysis_does_nothing(monkeypatch):
    monkeypatch.setattr(fi, "embeddings_enabled", lambda: False)
    svc = fi.FailureIntelService(trace_reader=object(), embedder=object(), cluster_engine=object())
    assert "error" in svc.rebuild_clusters("p")


@pytest.mark.parametrize(
    "comment,bare",
    [
        ("incorrect (confidence 0.91)", True),
        ("P(yes)=0.12 · pass when yes (threshold 0.5)", True),
        ("applies: rude 0.91, off topic 0.72 (threshold 0.5)", True),
        ("HTTP 503 (confidence 0.91)", False),
        ("refund promised without an eligibility check", False),
        ("", False),
    ],
)
def test_what_counts_as_a_bare_label(comment, bare):
    for tools in ([], [dict(type="TOOL", name="search_kb")]):
        sig = FailureSignature.compute([SimpleNamespace(name="judge", comment=comment)], tools)
        assert is_bare_verdict(sig.signature) is bare


def _blob(rng, centre, n, noise):
    x = centre + rng.normal(0, noise, (n, len(centre)))
    return x / np.linalg.norm(x, axis=1, keepdims=True)


def test_engine_does_not_invent_groups():
    """HDBSCAN always finds something in a cloud of points; only a clear gap may split an issue."""
    rng = np.random.default_rng(1)
    a, b = np.eye(64)[0], np.eye(64)[1]
    engine = ClusterEngine(min_cluster_size=2, umap_min_n=50)
    for noise in (0.02, 0.05, 0.1, 0.2):
        assert len(engine.split(_blob(rng, a, 40, noise))) == 1
    # Near-duplicate templates of one answer are tight, distinct, and still one subject.
    near = a + 0.4 * b
    assert (
        len(engine.split(np.vstack([_blob(rng, a, 10, 0.005), _blob(rng, near, 10, 0.005)]))) == 1
    )
    both = np.vstack([_blob(rng, a, 12, 0.05), _blob(rng, b, 8, 0.05)])
    assert [sorted(g) for g in engine.split(both)] == [list(range(12)), list(range(12, 20))]
    assert engine.split(both[:3]) == [[0, 1, 2]]


def test_engine_finds_subjects_in_a_large_issue():
    rng = np.random.default_rng(2)
    x = np.vstack([_blob(rng, np.eye(64)[k], n, 0.06) for k, n in enumerate((90, 60, 30))])
    engine = ClusterEngine(min_cluster_size=2, umap_min_n=500)
    groups = engine.split(x)
    assert [len(g) for g in groups] == [90, 60, 30]
    assert all(len(engine.split(x[g])) == 1 for g in groups)
