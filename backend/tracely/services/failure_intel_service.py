"""Failure-intelligence pipeline: embed failing runs -> pgvector -> UMAP+HDBSCAN ->
mechanism checks and evidence-based issue analysis.

Triggered on demand ("Analyze failures"). Enriches stable structural issues with embedding and LLM evidence. Needs `OPENROUTER_API_KEY`. All heavy imports are lazy.

The orchestration is a class (`FailureIntelService`) because there's a lot of shared state per
rebuild (the embedder, cluster engine, the per-trace summary and embed-text caches). Pure
pieces moved out: `domain.failure.text.embedding_text` / `summarize_failure`,
`domain.failure.clustering.ClusterEngine`, `infrastructure.llm.embeddings.Embedder`.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from types import SimpleNamespace

import structlog
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from tracely.domain.failure.clustering import ClusterEngine, apart, distance, profile
from tracely.domain.failure.signature import FailureSignature, features, is_bare_verdict
from tracely.domain.failure.text import embedding_text, summarize_failure
from tracely.domain.traces.spans import root_span
from tracely.infrastructure.db import issues as store
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import (
    ClusterMember,
    FailureCluster,
    FailureEmbedding,
)
from tracely.infrastructure.llm import analysis_agents as agents
from tracely.infrastructure.llm import provider
from tracely.infrastructure.llm.embeddings import Embedder, embeddings_enabled
from tracely.infrastructure.spans import TraceReader
from tracely.services.structural_clustering_service import StructuralClusteringService

log = structlog.get_logger()


class FailureIntelService:
    """Embedding-based clustering + LLM analysis for failing traces."""

    def __init__(
        self,
        trace_reader: TraceReader | None = None,
        embedder: Embedder | None = None,
        cluster_engine: ClusterEngine | None = None,
    ) -> None:
        self.trace_reader = trace_reader or TraceReader()
        self.embedder = embedder or Embedder()
        self.cluster_engine = cluster_engine or ClusterEngine()
        self.signatures = {}
        self.times = {}

    def rebuild_clusters(self, project_id: str) -> dict:
        """Recompute the per-agent embedding clusters for this project."""
        with provider.use_project_key(project_id):
            if not embeddings_enabled():
                return {"error": "OPENROUTER_API_KEY not configured"}

            reasons_by_tid = self.trace_reader.failing_trace_reasons(project_id)
            self.signatures = {}
            self.times = {}
            by_agent = self._group_by_agent(project_id, reasons_by_tid)

            issues = 0
            pruned = 0
            with SyncSessionLocal() as s:
                # The detector feed is bounded. Absence cannot prove resolution or deletion.
                for agent_id, items in by_agent.items():
                    issues += self._rebuild_agent(s, project_id, agent_id, items)
            log.info(
                "fi_rebuild", project_id=project_id, agents=len(by_agent), issues=issues, pruned=pruned
            )
            return {"agents": len(by_agent), "issues": issues, "pruned": pruned}

    # ── grouping + persistence helpers ────────────────────────────────────────

    def _group_by_agent(
        self, project_id: str, reasons_by_tid: dict[str, list[tuple[str, str]]]
    ) -> dict[str, list[tuple[str, str, str]]]:
        """For each failing trace, produce `(trace_id, summary_text, embedding_text)` and
        group by `agent_id`. Drops traces with no agent or no spans."""
        by_agent: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
        for tid, reasons in reasons_by_tid.items():
            spans = self.trace_reader.read_spans(project_id, tid)
            if not spans:
                continue
            agent_id = root_span(spans).get("agent_id")
            if not agent_id:
                continue
            self.signatures[tid] = FailureSignature.compute(
                [SimpleNamespace(name=n, comment=c) for n, c in reasons], spans
            )
            self.times[tid] = min(
                (store.utc(t) for span in spans if isinstance(t := span.get("start_time"), datetime)),
                default=datetime.now(timezone.utc),
            )
            # A bare judge label is the same words on every wrong answer: embedding it only pulls
            # unrelated subjects together.
            sig = self.signatures[tid].signature
            prefix = "" if is_bare_verdict(sig) else sig + " | "
            by_agent[agent_id].append(
                (tid, summarize_failure(spans, reasons), prefix + embedding_text(spans))
            )
        return by_agent

    @staticmethod
    def _delete_clusters(session: Session, cluster_ids: list[str]) -> int:
        """Delete the given FailureClusters and their ClusterMembers (no commit — the caller
        owns the transaction). Returns the number of clusters removed."""
        if not cluster_ids:
            return 0
        session.execute(delete(ClusterMember).where(ClusterMember.cluster_id.in_(cluster_ids)))
        session.execute(delete(FailureCluster).where(FailureCluster.id.in_(cluster_ids)))
        return len(cluster_ids)

    @classmethod
    def _prune_orphan_clusters(cls, session: Session, project_id: str, keep_agent_ids: set[str]) -> int:
        """Drop every cluster in this project whose agent is NOT being rebuilt this run, so the
        rebuild is project-wide-consistent. An empty `keep_agent_ids` means nothing is failing,
        so ALL of the project's clusters are pruned."""
        q = select(FailureCluster.id).where(FailureCluster.project_id == project_id)
        if keep_agent_ids:
            q = q.where(FailureCluster.agent_id.not_in(keep_agent_ids))
        orphan_ids = list(session.execute(q).scalars().all())
        n = cls._delete_clusters(session, orphan_ids)
        if n:
            session.commit()
        return n

    def _repair_legacy(self, session, project, agent, tids):
        """Recover mechanisms hidden by the original blanket number/quote mask.

        Only partition an untouched issue if every member was read. Keep the largest
        partition under the original URL. Leave partial windows and manual work alone.
        """
        included = set(tids)
        legacy = {
            m.cluster_id
            for m in store.memberships(session, project, agent)
            if not m.evidence and m.trace_id in included
        }
        if not legacy:
            return
        for cl in store.lock(session, project, legacy).values():
            if cl.status != "OPEN" or cl.triage or cl.candidate_case_id:
                continue
            members = store.elect(session, cl.id)
            if not members or any(m.trace_id not in included for m in members):
                continue
            partitions = defaultdict(list)
            for m in members:
                sig = self.signatures[m.trace_id]
                m.evidence = {"signature": sig.signature[:2000], "match": "reclassified"}
                m.added_at = self.times[m.trace_id]
                partitions[tuple(features(sig.signature)[0])].append(m.trace_id)
            groups = sorted(partitions.values(), key=lambda g: (-len(g), min(g)))
            primary = self.signatures[min(groups[0])]
            cl.signature = primary.signature[:2000]
            for group in groups[1:]:
                sig = self.signatures[min(group)]
                store.edit(session, project, cl.id, "split", sig.label, group, automatic=True)
            store.elect(session, cl.id)
        session.commit()

    def _separate_subjects(self, session, project, agent, vec) -> set[str]:
        """Split issues held together only by a bare judge label into one issue per subject.

        Returns the ids of the bare-label issues, which are then diagnosed one by one. What keeps
        repeated runs still: `evidence.placed` marks a member as placed, and only unmarked ones
        (ingest files them under the original issue) move to an issue split off earlier; and
        `ClusterEngine.split` finds nothing more in a group it returned.

        Issues a person curated, assigned or confirmed keep every member. Closed and promoted
        issues are not split, but still hand over arrivals that belong to a split-off issue.
        """
        ingest = StructuralClusteringService(session)
        known = {m.trace_id for m in store.memberships(session, project, agent)}
        for tid in sorted(vec):
            # Failures from before online grouping. Old news, so no "new failure mode" alert.
            if tid not in known and is_bare_verdict(self.signatures[tid].signature):
                ingest.assign(project, agent, tid, self.signatures[tid], self.times[tid], notify=False)

        clusters = {
            c.id: c
            for c in session.scalars(
                select(FailureCluster).where(
                    FailureCluster.project_id == project, FailureCluster.agent_id == agent
                )
            )
        }
        members = defaultdict(list)
        for m in store.memberships(session, project, agent):
            if m.trace_id in vec:
                members[m.cluster_id].append(m)
        bare = {
            cid
            for cid, ms in members.items()
            if is_bare_verdict(clusters[cid].signature)
            and all(is_bare_verdict(self.signatures[m.trace_id].signature) for m in ms)
        }

        def placed(m):
            return bool((m.evidence or {}).get("placed"))

        def group(ms):
            return profile([vec[m.trace_id] for m in ms])

        def held(cl):
            return any((cl.triage or {}).get(k) for k in ("curated", "owner", "confirmed"))

        def origin(cl):
            # The key, not the id: if the original is deleted, ingest recreates it under this key.
            return (cl.triage or {}).get("split_from", cl.cluster_key)

        def live(cl):
            """Follow merges: a person's merge also covers future matches."""
            seen = set()
            while cl and cl.status == "MERGED" and cl.id not in seen:
                seen.add(cl.id)
                cl = clusters.get((cl.triage or {}).get("redirect"))
            return cl.id if cl and cl.status != "MERGED" else None

        def move(src, dst, ms):
            store.edit(session, project, src, "move", dst, [m.trace_id for m in ms], automatic=True)
            for m in ms:
                members[src].remove(m)
                members[dst].append(m)
                store.recurred(
                    clusters[dst], self.times[m.trace_id], (m.evidence or {}).get("env", "")
                )

        families = defaultdict(set)
        for cl in clusters.values():
            families[origin(cl)].add(live(cl))

        def siblings(cid):
            """The other issues separated from the same original, by their placed members."""
            return {
                c: group(ms)
                for c in sorted(families[origin(clusters[cid])] - {None, cid})
                if (ms := [m for m in members[c] if placed(m)])
            }

        # 1. Arrivals since the last analysis join the issue already split off for their subject.
        moves = {}
        for cid in sorted(c for c in bare if not held(clusters[c])):
            others = siblings(cid)
            if not others:
                continue
            settled = [m for m in members[cid] if placed(m)]
            own = group(settled) if settled else None
            going = defaultdict(list)
            for m in members[cid]:
                if placed(m):
                    continue
                v = group([m])
                best = min(others, key=lambda c: distance(v, others[c]))
                if not apart(v, others[best]) and (
                    own is None or distance(v, others[best]) < distance(v, own)
                ):
                    going[best].append(m)
            # An issue is never emptied: that would be a merge.
            if sum(map(len, going.values())) < clusters[cid].count:
                moves[cid] = going
        for src, going in moves.items():
            for dst, ms in going.items():
                move(src, dst, ms)

        def split(ms):
            ms = sorted(ms, key=lambda m: m.trace_id)
            return [[ms[i] for i in g] for g in self.cluster_engine.split([vec[m.trace_id] for m in ms])]

        # 2. Whatever subjects are still mixed in one issue get an issue each.
        for cid in sorted(bare):
            cl = clusters[cid]
            if cl.status != "OPEN" or cl.candidate_case_id or held(cl):
                continue
            groups = split(members[cid])
            # The original URL stays with the largest group or, once diagnosed, with the subject
            # it was diagnosed for.
            groups.sort(key=lambda g: -sum(map(placed, g)))
            others = siblings(cid)
            for g in groups[1:]:
                near = [c for c in others if not apart(group(g), others[c])]
                if near:
                    # That subject has an issue already, so open no duplicate, unless the next run
                    # would split the two again.
                    best = min(near, key=lambda c: distance(group(g), others[c]))
                    if len(split(members[best] + g)) == 1:
                        move(cid, best, g)
                        continue
                label = self.signatures[g[0].trace_id].label
                tids = [m.trace_id for m in g]
                new = store.edit(session, project, cid, "split", label, tids, automatic=True)
                clusters[new] = session.get(FailureCluster, new)
                clusters[new].triage = {**clusters[new].triage, "split_from": origin(cl)}
                bare.add(new)
                members[cid] = [m for m in members[cid] if m not in g]
                members[new] = g
        for cid in bare:
            for m in members[cid]:
                # A member without evidence is still `_repair_legacy`'s to recover.
                if m.evidence and not placed(m) and not held(clusters[cid]):
                    m.evidence = {**m.evidence, "placed": True}
        session.commit()
        return bare

    # ── the per-agent rebuild (large, but cohesive — kept as one method) ──────

    def _rebuild_agent(
        self,
        session: Session,
        project_id: str,
        agent_id: str,
        items: list[tuple[str, str, str]],
    ) -> int:
        summary_by_tid = {tid: full for tid, full, _ in items}
        embed_by_tid = {tid: emb for tid, _, emb in items}

        # 1. embed (cache hits via `failure_embeddings`; the vector is keyed to the mechanism text)
        vec_by_tid = self._embed_with_cache(session, project_id, agent_id, items, embed_by_tid)

        # 2. cluster (in a fixed order: the feed has none, and labels may depend on it)
        tids = sorted(tid for tid, _, _ in items)
        labels = self.cluster_engine.labels_for([vec_by_tid[t] for t in tids])
        # Never feed contradictory HTTP/tool evidence to the model as one diagnosis.
        # Use the online assignment for noise and never override a manual boundary.
        import numpy as np

        self._repair_legacy(session, project_id, agent_id, tids)
        bare = self._separate_subjects(session, project_id, agent_id, vec_by_tid)
        known = {m.trace_id: m.cluster_id for m in store.memberships(session, project_id, agent_id)}
        curated = {
            c.id
            for c in session.scalars(
                select(FailureCluster).where(
                    FailureCluster.project_id == project_id, FailureCluster.agent_id == agent_id
                )
            )
            if (c.triage or {}).get("curated")
        }
        raw = defaultdict(list)
        for tid, lab in zip(tids, labels):
            sig = self.signatures[tid]
            anchors, path, _ = features(sig.signature)
            cid = known.get(tid)
            if cid in bare:
                # Already one subject per issue: diagnose each issue once, on its own members.
                raw[cid, (), ()].append(tid)
                continue
            bucket = (cid or sig.key) if lab == -1 or cid in curated or len(tids) < 4 else lab
            raw[bucket, tuple(anchors), tuple(path)].append(tid)

        analyses = []
        self.mergeable = set()
        for (bucket, _, _), ctids in sorted(raw.items(), key=lambda item: -len(item[1])):
            if len(analyses) >= 100 or (len(ctids) == 1 and len(tids) > 15):
                # Do not bill one model call per outlier. Keep the structural
                # evidence visible, including traces from before online grouping.
                for t in ctids:
                    if t not in known:
                        sig = self.signatures[t]
                        fallback = agents.ClusterAnalysis(
                            title=sig.label,
                            description="",
                            severity="",
                            taxonomy=sig.taxonomy,
                            proposed_fix="",
                        )
                        analyses.append((fallback, [t]))
                continue
            x = np.asarray([vec_by_tid[t] for t in ctids], dtype=float)
            x /= np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-12)
            # Maximum summed cosine similarity is the cosine medoid. Then sample
            # farthest-first so the prompt also covers less common variants.
            selection = [int(np.argmax(x @ x.sum(axis=0)))]
            nearest = x @ x[selection[0]]
            # HDBSCAN can chain distant endpoints. Every member must also be close
            # to the actual central trace before identities are combined.
            if not isinstance(bucket, str) and min(nearest) >= 0.87:
                self.mergeable.add(frozenset(ctids))
            while len(selection) < min(15, len(ctids)):
                nearest[selection] = 2
                selection.append(int(np.argmin(nearest)))
                nearest = np.maximum(nearest, x @ x[selection[-1]])
            sample = [ctids[i] for i in selection]
            text = "\n\n".join(f"[trace {t}]\n{summary_by_tid[t]}" for t in sample)
            analyses.append(
                (agents.analyze_cluster(text), [sample[0], *(t for t in ctids if t != sample[0])])
            )
        # Consolidation is constrained by the evidence above. Never let generated
        # indices silently drop a group or overwrite an unrelated investigation.
        groups = [
            agents.IssueGroup(title=a.title, description=a.description, member_cluster_indices=[i])
            for i, (a, _) in enumerate(analyses)
        ]
        return self._replace_with_issues(session, project_id, agent_id, analyses, groups)

    def _embed_with_cache(
        self,
        session: Session,
        project_id: str,
        agent_id: str,
        items: list[tuple[str, str, str]],
        embed_by_tid: dict[str, str],
    ) -> dict[str, list[float]]:
        """Embed mechanism texts that aren't already cached in `failure_embeddings`. The row keeps
        the text that was embedded, so a change to what we embed refreshes the vector."""
        vec_by_tid: dict[str, list[float]] = {}
        to_embed = []
        for tid, _, _ in items:
            row = session.get(FailureEmbedding, {"project_id": project_id, "trace_id": tid})
            if row is not None and row.summary == embed_by_tid[tid][:4000]:
                vec_by_tid[tid] = row.embedding
            else:
                to_embed.append(tid)
        if to_embed:
            vecs = self.embedder.embed([embed_by_tid[t] for t in to_embed])
            now = datetime.now(timezone.utc)
            for tid, vec in zip(to_embed, vecs):
                session.merge(
                    FailureEmbedding(
                        trace_id=tid,
                        project_id=project_id,
                        agent_id=agent_id,
                        summary=embed_by_tid[tid][:4000],
                        embedding=vec,
                        created_at=now,
                    )
                )
                vec_by_tid[tid] = vec
            session.commit()
        return vec_by_tid

    def _replace_with_issues(
        self,
        session: Session,
        project_id: str,
        agent_id: str,
        analyses: list[tuple],
        groups,
    ) -> int:
        known = {m.trace_id: m.cluster_id for m in store.memberships(session, project_id, agent_id)}
        existing = store.lock(session, project_id, set(known.values()))
        seen = set()
        now = datetime.now(timezone.utc)
        for g in groups:
            idxs = [i for i in g.member_cluster_indices if 0 <= i < len(analyses)]
            if not idxs:
                continue
            tids = list(dict.fromkeys(t for i in idxs for t in analyses[i][1]))
            summaries = {ts.trace_id: ts.summary for i in idxs for ts in analyses[i][0].trace_summaries}
            analysis = analyses[idxs[0]][0]
            targets = sorted(
                {known[t] for t in tids if t in known and known[t] in existing},
                key=lambda cid: (-sum(known.get(t) == cid for t in tids), cid),
            )
            if len(targets) > 1 and frozenset(tids) in getattr(self, "mergeable", set()):
                # Only merge complete, untouched groups. Never absorb the rest of
                # a large issue when the detector feed contained only a sample.
                common = set(tids)
                eligible = [
                    existing[i]
                    for i in targets
                    if not existing[i].triage
                    and existing[i].status == "OPEN"
                    and not existing[i].candidate_case_id
                    and all(m.trace_id in common for m in store.elect(session, i))
                ]
                eligible.sort(key=lambda c: (-c.count, c.first_seen_at, c.id))
                for source in eligible[1:]:
                    store.edit(session, project_id, source.id, "merge", eligible[0].id, automatic=True)
                    targets.remove(source.id)
                    for t in tids:
                        if known.get(t) == source.id:
                            known[t] = eligible[0].id
            new = [t for t in tids if t not in known]
            if new:
                sig = getattr(self, "signatures", {}).get(new[0])
                cl = next(
                    (
                        existing[i]
                        for i in targets
                        if sig
                        and sig.matches(existing[i].signature, 0.5)
                        and not (existing[i].triage or {}).get("curated")
                    ),
                    None,
                )
                if cl is None:
                    key = (
                        sig.key
                        if sig
                        else hashlib.sha256(",".join(sorted(new)).encode()).hexdigest()[:16]
                    )
                    cl = session.scalar(
                        select(FailureCluster).where(
                            FailureCluster.project_id == project_id,
                            FailureCluster.agent_id == agent_id,
                            FailureCluster.cluster_key == key,
                        )
                    )
                    if cl is not None and cl.status == "MERGED":
                        cl = existing.get((cl.triage or {}).get("redirect"))
                        if not cl:
                            continue
                    if cl is None:
                        times = [getattr(self, "times", {}).get(t, now) for t in new]
                        cl = FailureCluster(
                            id=str(uuid.uuid4()),
                            project_id=project_id,
                            agent_id=agent_id,
                            cluster_key=key,
                            signature=sig.signature[:2000] if sig else "",
                            first_seen_at=min(times),
                            last_seen_at=max(times),
                        )
                        session.add(cl)
                        session.flush()
                    existing[cl.id] = cl
                    targets.append(cl.id)
                for tid in new:
                    ts = getattr(self, "times", {}).get(tid, now)
                    known[tid] = cl.id
                    signature = getattr(self, "signatures", {}).get(tid)
                    session.add(
                        ClusterMember(
                            cluster_id=cl.id,
                            trace_id=tid,
                            added_at=ts,
                            summary=summaries.get(tid, "")[:1000],
                            evidence={
                                "match": "semantic",
                                "signature": signature.signature[:2000] if signature else "",
                            },
                        )
                    )
                    cl.last_seen_at = max(store.utc(cl.last_seen_at), ts)
                    cl.first_seen_at = min(store.utc(cl.first_seen_at), ts)
            for cid in targets:
                cl = existing[cid]
                members = store.elect(session, cid)
                cl.count = len(members)
                if cid in seen or cl.status == "MERGED":
                    continue
                seen.add(cid)
                if not (cl.triage or {}).get("renamed"):
                    cl.label = g.title[:256]
                cl.description = g.description[:4000]
                cl.taxonomy = analysis.taxonomy[:64]
                cl.severity = analysis.severity[:16]
                cl.proposed_fix = analysis.proposed_fix[:4000]
                cl.method = "embedding" if analysis.severity else "signature"
                if {m.trace_id for m in members} == set(tids):
                    for member in members:
                        member.is_medoid = member.trace_id == tids[0]
        session.commit()
        return len(seen)
