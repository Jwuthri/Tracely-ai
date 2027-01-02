"""Connected repositories and proposed fixes. Callers own the transaction."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, delete, or_, select, update
from sqlalchemy.orm import Mapped, mapped_column

from tracely.infrastructure.db.base import Base
from tracely.infrastructure.db.models import Agent, EvaluationCase, GateCase, GateRun

# A worker or request that died mid-way leaves its row in an active state. After this long the
# row is free to be taken again.
WRITING_LIMIT = timedelta(minutes=30)
OPENING_LIMIT = timedelta(minutes=5)


def now() -> datetime:
    return datetime.now(UTC)


class GitHubRepository(Base):
    """Where one agent's code lives. The token is Fernet-encrypted and never returned."""

    __tablename__ = "github_repositories"

    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    host: Mapped[str] = mapped_column(String(300))
    repo: Mapped[str] = mapped_column(String(200))
    path: Mapped[str] = mapped_column(String(500), default="")
    token_encrypted: Mapped[str] = mapped_column(String(2000))
    token_expires: Mapped[str] = mapped_column(String(40), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FixProposal(Base):
    """One proposed fix. PENDING → RUNNING → READY | NO_FIX | FAILED, then OPENING → OPENED.

    `evidence` holds trace ids and file paths, never trace text: the traces stay the source."""

    __tablename__ = "fix_proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    cluster_id: Mapped[str] = mapped_column(
        ForeignKey("failure_clusters.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    error: Mapped[str] = mapped_column(String(1000), default="")
    host: Mapped[str] = mapped_column(String(300))
    repo: Mapped[str] = mapped_column(String(200))
    base_sha: Mapped[str] = mapped_column(String(64), default="")
    diagnosis: Mapped[str] = mapped_column(Text, default="")
    diff: Mapped[str] = mapped_column(Text, default="")
    files: Mapped[list] = mapped_column(JSON, default=list)
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    requested_by: Mapped[str | None] = mapped_column(String(36))
    opened_by: Mapped[str | None] = mapped_column(String(36))
    # Saved before the branch is made, so a retry can tell its own branch from somebody else's.
    commit_sha: Mapped[str] = mapped_column(String(64), default="")
    pr_number: Mapped[int | None] = mapped_column(Integer)
    pr_state: Mapped[str] = mapped_column(String(16), default="")  # draft | open | merged | closed | untracked
    head_sha: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


def repositories(s, project):
    return s.execute(
        select(GitHubRepository, Agent.slug)
        .join(Agent, Agent.id == GitHubRepository.agent_id)
        .where(GitHubRepository.project_id == project)
        .order_by(Agent.slug)
    ).all()


def repository(s, project, agent):
    row = s.get(GitHubRepository, agent)
    return row if row and row.project_id == project else None


def connect(s, project, agent, **values):
    row = repository(s, project, agent)
    if not row:
        row = GitHubRepository(agent_id=agent, project_id=project)
        s.add(row)
    for key, value in values.items():
        setattr(row, key, value)
    return row


def disconnect(s, project, agent):
    return bool(
        s.execute(
            delete(GitHubRepository).where(
                GitHubRepository.project_id == project, GitHubRepository.agent_id == agent
            )
        ).rowcount
    )


def proposal(s, project, pid):
    row = s.get(FixProposal, pid)
    return row if row and row.project_id == project else None


def _history(project, cluster):
    return (
        select(FixProposal)
        .where(FixProposal.project_id == project, FixProposal.cluster_id == cluster)
        .order_by(FixProposal.created_at.desc())
    )


def in_progress(s, project, cluster):
    """The proposal that blocks another: being written, being opened, or an unmerged pull request."""
    t = now()
    p = FixProposal
    return s.scalar(
        _history(project, cluster)
        .where(
            or_(
                p.status.in_(("PENDING", "RUNNING")) & (p.updated_at > t - WRITING_LIMIT),
                (p.status == "OPENING") & (p.updated_at > t - OPENING_LIMIT),
                (p.status == "OPENED") & p.pr_state.in_(("draft", "open")),
            )
        )
        .limit(1)
    )


def current(s, project, cluster):
    """What the issue shows: the one in progress, else the newest."""
    return in_progress(s, project, cluster) or s.scalar(_history(project, cluster).limit(1))


def claim(s, pid, status, to, **values):
    """Move a proposal on only if it is still in `status`: of two clicks or two deliveries of one
    task, one wins. An OPENING row whose request died can be claimed again."""
    was = FixProposal.status == status
    if to == "OPENING":
        was |= (FixProposal.status == to) & (FixProposal.updated_at <= now() - OPENING_LIMIT)
    return (
        s.execute(
            update(FixProposal)
            .where(FixProposal.id == pid, was)
            .values(status=to, updated_at=now(), **values)
            .execution_options(synchronize_session=False)
        ).rowcount
        == 1
    )


def move(s, project, source, target):
    """A merged issue's proposals follow its traces, so its open pull request stays in view."""
    s.execute(
        update(FixProposal)
        .where(FixProposal.project_id == project, FixProposal.cluster_id == source)
        .values(cluster_id=target)
        .execution_options(synchronize_session=False)
    )


def gateable(s, project, agent, ids):
    """The cases a gate would replay, each with the version and recording it has now."""
    rows = s.scalars(
        select(EvaluationCase).where(
            EvaluationCase.project_id == project,
            EvaluationCase.agent_id == agent,
            EvaluationCase.status == "PROMOTED",
            EvaluationCase.id.in_(ids),
        )
    )
    return {c.id: (c.version or 1, c.artifact_digest or "") for c in rows}


def gates(s, project, agent, commit):
    """Gate runs on exactly this commit, newest first, each with its (verdict, detail) per case."""
    runs = list(
        s.scalars(
            select(GateRun)
            .where(
                GateRun.project_id == project, GateRun.agent_id == agent, GateRun.git_ref == commit
            )
            .order_by(GateRun.created_at.desc())
            .limit(20)
        )
    )
    verdicts = {r.id: {} for r in runs}
    for gate, case, verdict, detail in s.execute(
        select(
            GateCase.gate_run_id, GateCase.evaluation_case_id, GateCase.verdict, GateCase.detail
        ).where(
            GateCase.gate_run_id.in_(verdicts), GateCase.evaluation_case_id.is_not(None)
        )
    ):
        verdicts[gate][case] = (verdict, detail or {})
    return [(r, verdicts[r.id]) for r in runs]
