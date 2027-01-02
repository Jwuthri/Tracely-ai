"""Postgres registry models (SQLAlchemy 2.0). Canonical entities per design 00/09.

Enums are stored as String for migration simplicity; values are the canonical sets.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tracely.config import settings
from tracely.infrastructure.db.base import Base


class AgentKind(str, enum.Enum):
    SINGLE = "SINGLE"
    MULTI_AGENT = "MULTI_AGENT"
    WORKFLOW = "WORKFLOW"


class AgentRole(str, enum.Enum):
    SUPERVISOR = "SUPERVISOR"
    WORKER = "WORKER"
    PLANNER = "PLANNER"
    EXECUTOR = "EXECUTOR"
    GENERIC = "GENERIC"


class Organization(Base):
    """The account a person or company signs up as — the tier ABOVE workspaces (migration 0023).

    People are members of an organization, never of a single workspace: access to a project is
    derived from membership in the project's organization (`auth/principal.select_membership`).
    That makes cross-tenant access structurally impossible rather than policed — there is no
    "invite someone to one workspace" path to get wrong.

    `kind` decides the shape of the account:
      - `personal` — one human, exactly 1 workspace and 1 seat. Cannot be joined, ever.
      - `company`  — a team: several workspaces and seats, bounded by the plan.
    Billing lives here too (plan + Stripe subscription): a company buys one subscription, not one
    per workspace, and the monthly trace quota is the sum over the org's workspaces.
    """

    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(16), default="personal", server_default="personal")
    # `free | pro | unlimited` — `unlimited` is for operator orgs (set via SQL) and is never
    # written by webhooks.
    plan: Mapped[str] = mapped_column(String(16), default="free", server_default="free")
    stripe_customer_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    subscription_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # `created` of the newest Stripe event applied to this org (unix seconds). Stripe does NOT
    # guarantee delivery order and retries for days, so an older event arriving after a newer one
    # would re-apply a stale plan — a cancelled subscription quietly going back to Pro. NULL on
    # every row that predates this, which just means the next event is the first one compared.
    subscription_event_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    projects: Mapped[list["Project"]] = relationship(back_populates="organization")
    members: Mapped[list["OrgMembership"]] = relationship(back_populates="organization")


class OrgMembership(Base):
    """A user's seat in an organization, with the role that applies to all of its workspaces."""

    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_org_membership_org_user"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16), default="MEMBER")  # OWNER | ADMIN | MEMBER
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    organization: Mapped[Organization] = relationship(back_populates="members")
    user: Mapped["User"] = relationship()


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_projects_source_external"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(256))
    # The account this workspace belongs to (migration 0023). Everyone who can reach this project
    # reaches it through an OrgMembership here. NULL only for projects with no human owner at all
    # (CLI-seeded, dev mode): unreachable by session auth, usable by ingest key, quota-counted on
    # its own.
    organization_id: Mapped[str | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # tenancy source: "local" (self-host workspace) or "clerk" (org/personal provisioned from Clerk)
    source: Mapped[str] = mapped_column(String(16), default="local")
    # Clerk org_id, or "user:<clerk_user_id>" for a personal workspace; NULL for local single-workspace
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # This workspace's own OpenRouter key (Fernet-encrypted, see infrastructure/llm/provider.py),
    # used for every LLM eval call instead of the server-wide OPENROUTER_API_KEY. NULL = server key.
    openrouter_api_key_encrypted: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # NULL leaves inactivity warnings disabled, including on existing workspaces.
    replay_retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ingestion_warning_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    monthly_budget_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_rates: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    budget_notifications: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    trend_library: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Workspace UI defaults (migration 0032): today only `hiddenTypes` — span types the trace
    # views hide by default. A browser's explicit localStorage filter overrides these.
    ui_prefs: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The workspace's rolling-summary budget (migration 0037): `{max_tokens, step_max_tokens}`,
    # validated by `domain/evaluation/rolling_summary.summary_budget`. NULL = server defaults.
    rolling_summary_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The OpenRouter model the in-app assistant answers on (migration 0039). NULL = the server
    # default (`Settings.assistant_model`).
    assistant_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Hosted-cloud billing (migration 0021). `free | pro | unlimited` — `unlimited` is for
    # operator workspaces (set via SQL) and is never written by webhooks. Both defaults (Python +
    # server) so none of the Project-creation sites need to name the column.
    # Legacy billing columns (migrations 0021/0022), superseded by the same fields on
    # Organization. No code reads them any more; kept one release so a rollback still finds its
    # data, dropped in a later cleanup migration.
    plan: Mapped[str] = mapped_column(String(16), default="free", server_default="free")
    billing_owner_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    stripe_customer_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    subscription_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    organization: Mapped[Organization | None] = relationship(back_populates="projects")
    ingest_keys: Mapped[list["IngestKey"]] = relationship(back_populates="project")
    agents: Mapped[list["Agent"]] = relationship(back_populates="project")
    memberships: Mapped[list["Membership"]] = relationship(back_populates="project")


class UsageCounter(Base):
    """One row per (project, UTC calendar month): how many externally-ingested traces landed.

    Written by the worker's counting hook (`services/quota_service.py`), read by the OTLP edge
    gate and the billing usage endpoint. Deliberately NOT part of the project data wipe — the
    wipe clears trace-derived product data, and clearing this would make it a self-serve monthly
    quota reset.
    """

    __tablename__ = "usage_counters"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    period: Mapped[str] = mapped_column(String(7), primary_key=True)  # "YYYY-MM", UTC
    traces: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class IngestKey(Base):
    __tablename__ = "ingest_keys"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    # Plaintext of a key made before 0082, until the nightly sweep clears it 14 days later. Never read back to
    # anyone, never written for a new key (`auth/ingest_keys.py`).
    key: Mapped[str | None] = mapped_column(String(128), unique=True, index=True, nullable=True)
    digest: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(100), default="", server_default="")
    prefix: Mapped[str] = mapped_column(String(16), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When 0082 hashed this key: starts the clock on clearing its plaintext. Null on newer keys.
    migrated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Set only on the short-lived keys Tracely mints for itself (connection check, demo seeder).
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped[Project] = relationship(back_populates="ingest_keys")


class UserAction(Base):
    """Who did what, when. Append-only: the product has no route that edits or deletes a row, and
    only the retention sweep removes one. No foreign keys, so an entry outlives whatever it names."""

    __tablename__ = "user_actions"
    __table_args__ = (Index("ix_user_actions_org_id", "organization_id", "id"),)

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    organization_id: Mapped[str] = mapped_column(String(36))
    project_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor: Mapped[str] = mapped_column(String(320))  # email or key name, as it was at the time
    actor_kind: Mapped[str] = mapped_column(String(16))  # local | clerk | experiment | ingest
    area: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(128))
    target: Mapped[str] = mapped_column(String(300), default="")
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class User(Base):
    """A human identity. In local mode, `password_hash` is set (argon2). In clerk mode the user is
    upserted from a verified Clerk JWT (`external_id` = Clerk user id, `password_hash` NULL).
    Email/external_id are unique *per source* so the two backends never collide."""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_users_source_external"),
        # email is unique only among local accounts (Clerk emails may be unknown/empty/duplicated)
        Index(
            "uq_users_local_email",
            "email",
            unique=True,
            postgresql_where=text("source = 'local'"),
            sqlite_where=text("source = 'local'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(320), index=True)
    source: Mapped[str] = mapped_column(String(16), default="local")
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str] = mapped_column(String(256), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Stamped into every session token as `tv` and checked on each request; bumping it ends every
    # session issued before now (see `auth/tokens.py`). Sessions are stateless, so this counter is
    # the only thing that can revoke one.
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    memberships: Mapped[list["Membership"]] = relationship(back_populates="user")


class Membership(Base):
    """LEGACY per-project membership, superseded by `OrgMembership` (migration 0023).

    Access is now derived from the organization, so nothing reads or writes this table. Its rows
    are kept for one release as the rollback path for the 0023 backfill; a later migration drops
    it."""

    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", "project_id", name="uq_membership_user_project"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    role: Mapped[str] = mapped_column(String(16), default="MEMBER")  # OWNER | ADMIN | MEMBER
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped[User] = relationship(back_populates="memberships")
    project: Mapped[Project] = relationship(back_populates="memberships")


class PasswordReset(Base):
    """A single-use password-reset grant (local mode only; Clerk owns resets in hosted mode).

    Mirrors `Invitation`: only the sha256 of the raw token is stored, so a database dump cannot be
    replayed into account takeover. Rows are consumed (`used_at`) rather than deleted, so a
    reused link is rejected loudly instead of silently minting a second reset.
    """

    __tablename__ = "password_resets"
    __table_args__ = (UniqueConstraint("token_hash", name="uq_password_resets_token_hash"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Invitation(Base):
    """A pending invite to join an ORGANIZATION (local mode only; Clerk owns invites in hosted
    mode). Only the sha256 of the raw token is stored; the raw token is shown once at creation.

    Accepting grants an `OrgMembership`, i.e. access to every workspace in that org — there is no
    way to invite someone into a single workspace, which is what keeps tenants from bleeding into
    each other."""

    __tablename__ = "invitations"
    __table_args__ = (UniqueConstraint("token_hash", name="uq_invitations_token_hash"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # Legacy: what invites targeted before 0023. NULL on every invite created since.
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id"), nullable=True, index=True
    )
    email: Mapped[str] = mapped_column(String(320), index=True)
    role: Mapped[str] = mapped_column(String(16), default="MEMBER")
    token_hash: Mapped[str] = mapped_column(String(64))
    invited_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="PENDING")  # PENDING|ACCEPTED|REVOKED|EXPIRED
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Agent(Base):
    __tablename__ = "agents"
    release_policy: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (UniqueConstraint("project_id", "slug", name="uq_agent_project_slug"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    slug: Mapped[str] = mapped_column(String(128), index=True)
    display_name: Mapped[str] = mapped_column(String(256), default="")
    kind: Mapped[str] = mapped_column(String(32), default=AgentKind.SINGLE.value)
    role: Mapped[str] = mapped_column(String(32), default=AgentRole.GENERIC.value)
    framework: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    project: Mapped[Project] = relationship(back_populates="agents")
    versions: Mapped[list["AgentVersion"]] = relationship(back_populates="agent")


class AgentVersion(Base):
    __tablename__ = "agent_versions"
    __table_args__ = (
        UniqueConstraint("agent_id", "config_hash", name="uq_agentversion_agent_confighash"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    config_hash: Mapped[str] = mapped_column(String(64), index=True)
    label: Mapped[str] = mapped_column(String(256), default="")
    git_sha: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    agent: Mapped[Agent] = relationship(back_populates="versions")


class EvaluationSuite(Base):
    __tablename__ = "evaluation_suites"
    __table_args__ = (
        UniqueConstraint("project_id", "agent_id", "slug", name="uq_suite_project_agent_slug"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    agent_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), nullable=True, index=True)
    slug: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(256), default="")
    kind: Mapped[str] = mapped_column(String(32), default="REGRESSION")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvaluationCase(Base):
    __tablename__ = "evaluation_cases"
    __table_args__ = (
        UniqueConstraint("project_id", "agent_id", "input_digest", name="uq_case_project_agent_inputdigest"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    level: Mapped[str] = mapped_column(String(32), default="AGENT_RUN")
    title: Mapped[str] = mapped_column(String(512), default="")
    input_digest: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT")
    origin: Mapped[str] = mapped_column(String(32), default="MANUAL")
    source_trace_id: Mapped[str] = mapped_column(String(64), default="")
    source_span_id: Mapped[str] = mapped_column(String(64), default="")
    agent_version_first_failed: Mapped[str | None] = mapped_column(String(36), nullable=True)
    fixture_bundle_s3_key: Mapped[str] = mapped_column(String(512), default="")
    # The durable artifact (W3, migration 0034): input + fixtures + expectations + judge identity
    # + provenance for THIS case version, so the case executes after its source trace expires.
    # Empty = no artifact yet (a legacy case, or one whose source was gone before backfill).
    artifact_s3_key: Mapped[str] = mapped_column(String(512), default="")
    artifact_digest: Mapped[str] = mapped_column(String(64), default="")
    reference_trajectory: Mapped[dict] = mapped_column(JSON, default=dict)
    assertions: Mapped[dict] = mapped_column(JSON, default=dict)
    match_mode: Mapped[str] = mapped_column(String(16), default="superset")
    # SOURCE-FAILURE evidence only: the source trace fails the contract (W4 renamed the meaning,
    # not the column). It never says a fix was observed.
    fail_to_pass_validated: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    # CANDIDATE-VERIFIED evidence (0035): a specific candidate execution passed the contract at
    # `verified_case_version`. Stale once the case version moves on; never backfilled from
    # `fail_to_pass_validated`.
    verified_candidate_trace_id: Mapped[str] = mapped_column(String(64), default="")
    verified_case_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[str] = mapped_column(String(64), default="")  # "gate:<id>" | "replay"
    created_by: Mapped[str] = mapped_column(String(128), default="ui")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProjectMilestone(Base):
    """First-time activation outcomes per workspace (W6, migration 0036) — see
    `services/milestones.py`. One row per (project, milestone); the first occurrence wins, except
    that the first real occurrence replaces a sample (seeded demo) one."""

    __tablename__ = "project_milestones"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    name: Mapped[str] = mapped_column(String(48), primary_key=True)
    first_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sample: Mapped[bool] = mapped_column(Boolean, default=False)  # seeded demo, not the customer's agent
    integration: Mapped[str] = mapped_column(String(64), default="")
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)  # since first_trace_received
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class ProjectModel(Base):
    """A model a workspace added to its own model list from OpenRouter's catalog (migration
    0044) — on top of the built-in list (`provider._CURATED_MODELS`), in every model picker.
    Removing a row never touches what already names the model: a column or audit on it keeps
    running on it."""

    __tablename__ = "project_models"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    model_id: Mapped[str] = mapped_column(String(128), primary_key=True)  # an OpenRouter id
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvaluationSuiteCase(Base):
    __tablename__ = "evaluation_suite_cases"

    suite_id: Mapped[str] = mapped_column(ForeignKey("evaluation_suites.id"), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("evaluation_cases.id"), primary_key=True)
    pinned_case_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CaseReplay(Base):
    __tablename__ = "case_replays"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("evaluation_cases.id"), index=True)
    candidate_trace_id: Mapped[str] = mapped_column(String(64))
    verdict: Mapped[str] = mapped_column(String(16))  # PASS | FAIL | INCOMPLETE (0033 widened)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GateRun(Base):
    __tablename__ = "gate_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    env: Mapped[str] = mapped_column(String(16), default="ci")
    git_ref: Mapped[str] = mapped_column(String(80), default="")
    pr_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="RUNNING")
    # The execution manifest (0035): which CI run produced the candidates (traces stamped
    # `tracely.replay.run_id`) and under which mode. Empty run_id = legacy digest pairing.
    run_id: Mapped[str] = mapped_column(String(64), default="")
    execution_mode: Mapped[str] = mapped_column(String(16), default="")
    total: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    # cases graded INCOMPLETE (a required check could not run) — blocking, not a pass (0033)
    incomplete: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    # Simulated gates (0076). The URL this run drove instead of the saved endpoint ("" = the saved
    # one), and whether the agent said it runs `git_ref`: VERIFIED | UNVERIFIED | MISMATCH, or ""
    # when there was nothing to check. `served_revision` is the commit the agent named.
    endpoint_url: Mapped[str] = mapped_column(String(1000), default="")
    revision_check: Mapped[str] = mapped_column(String(16), default="")
    served_revision: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GateCase(Base):
    """One graded unit inside a gate run — either a promoted regression case replayed against a
    candidate trace, or an emulated conversation driven against the agent's endpoint. Exactly one
    of `evaluation_case_id` / `scenario_id` is set; for a scenario, `candidate_trace_id` holds the
    conversation (thread) id and `detail["trace_ids"]` the per-turn traces."""

    __tablename__ = "gate_cases"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    gate_run_id: Mapped[str] = mapped_column(ForeignKey("gate_runs.id"), index=True)
    evaluation_case_id: Mapped[str | None] = mapped_column(
        ForeignKey("evaluation_cases.id"), nullable=True
    )
    scenario_id: Mapped[str | None] = mapped_column(ForeignKey("scenarios.id"), nullable=True)
    candidate_trace_id: Mapped[str] = mapped_column(String(64), default="")
    verdict: Mapped[str] = mapped_column(String(16))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class AgentEndpoint(Base):
    """How Tracely reaches a customer's agent over HTTP to drive an emulated conversation.

    One row per agent. The bearer token is Fernet-encrypted at rest with the same
    `SECRETS_ENCRYPTION_KEY` machinery as a workspace's own OpenRouter key — it is a customer
    credential for a system we call out to, and must never be readable from a DB dump or echoed
    back by the API.
    """

    __tablename__ = "agent_endpoints"

    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    url: Mapped[str] = mapped_column(String(1000))
    auth_header: Mapped[str] = mapped_column(String(64), default="Authorization")
    auth_scheme: Mapped[str] = mapped_column(String(32), default="Bearer")
    token_encrypted: Mapped[str] = mapped_column(String(2000), default="")
    extra_headers: Mapped[dict] = mapped_column(JSON, default=dict)
    # Merged into every request body — the fields a real API needs alongside the message
    # (tenant_id, user_id, locale, channel). Query params need no equivalent: they ride along in
    # `url`, which is posted verbatim.
    extra_body: Mapped[dict] = mapped_column(JSON, default=dict)
    # Dotted path to the assistant's text in the response body. Empty = try the common shapes
    # (see SimulationService._extract_reply), which covers OpenAI-compatible and most bespoke APIs.
    reply_path: Mapped[str] = mapped_column(String(200), default="")
    # Body key carrying the session id, so the agent keeps server-side state across the turns of
    # one scenario.
    session_key: Mapped[str] = mapped_column(String(120), default="conversation_id")
    # Dotted path to a session id the endpoint MINTS in its response (e.g. `session_id`).
    #
    # Two conventions exist and they are opposites. Most APIs accept a client-supplied id: we send
    # ours under `session_key` on every turn and they key their state off it — that is the default,
    # `session_path` empty. Others own the identity: turn 1 carries no session at all, the response
    # names one, and every later turn must echo THAT value back. Setting this switches to the
    # second: turn 1 omits `session_key`, and turns 2..N send what the endpoint returned. Without
    # it such an endpoint starts a brand-new conversation on every turn and the scenario grades
    # three disconnected greetings.
    session_path: Mapped[str] = mapped_column(String(200), default="")
    timeout_s: Mapped[int] = mapped_column(Integer, default=60)
    # Hosts a run may target instead of `url` (`tracely simulate --endpoint-url`), as
    # `{"host": "pr-*.acme.dev", "credentials": bool}`. Written by a signed-in user only: it is
    # what stops an ingest key from choosing where the token goes (domain/simulation/target.py).
    approved_hosts: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Scenario(Base):
    """A multi-turn conversation to run against the agent's endpoint.

    `SCRIPTED` replays `turns` verbatim — authored by hand, or imported from a real production
    thread (`source_thread_id`), which is the interesting case: the conversation that broke in
    production becomes the conversation that gates the PR claiming to fix it.

    `ADVERSARIAL` has no fixed turns. An attacker LLM is given `goal` and improvises up to
    `max_turns`, so the suite probes for the failure instead of re-checking a known one.
    """

    __tablename__ = "scenarios"
    __table_args__ = (Index("ix_scenario_project_agent", "project_id", "agent_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    title: Mapped[str] = mapped_column(String(512), default="")
    kind: Mapped[str] = mapped_column(String(16), default="SCRIPTED")
    turns: Mapped[list] = mapped_column(JSON, default=list)
    goal: Mapped[str] = mapped_column(Text, default="")
    max_turns: Mapped[int] = mapped_column(Integer, default=6)
    # ADVERSARIAL only: the OpenRouter model id the attacker role-plays with. Blank = the server's
    # `attacker_model` (then the default judge model). SCRIPTED replays fixed turns, so it has no
    # attacker to pick a model for.
    attacker_model: Mapped[str] = mapped_column(String(120), default="")
    # No rollout FK. The authored regression survives retirement of the audit.
    audit_rollout_id: Mapped[str | None] = mapped_column(String(36), index=True, unique=True)
    audit_evidence: Mapped[dict | None] = mapped_column(JSON, deferred=True)
    audit_dismissed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    source_thread_id: Mapped[str] = mapped_column(String(64), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(128), default="ui")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EvalChainProgress(Base):
    """How far a sequential evaluator's durable conversation has advanced through a thread.

    `turn_ids` is the ordered list of traces already graded onto the column's conversation;
    `last_payload` is the chained context the NEXT turn is seeded with (`CFG_PREVIOUS`). The
    settled-thread pass uses this to grade only new turns; a stored prefix that stops matching
    the thread's turn order forces a rebuild from turn 1 (see `EvaluationService.evaluate_thread`).
    """

    __tablename__ = "eval_chain_progress"

    project_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    score_name: Mapped[str] = mapped_column(String(80), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(256), primary_key=True)
    turn_ids: Mapped[list] = mapped_column(JSON, default=list)
    last_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Evaluator(Base):
    """A user-configured online evaluator. The runner loads the project's enabled rows and runs
    them on each trace (filtered by agent/env, sampled). The built-in checks are seeded as editable
    records, not hardcoded defaults."""

    __tablename__ = "evaluators"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(400), default="")
    kind: Mapped[str] = mapped_column(String(16))
    score_name: Mapped[str] = mapped_column(String(80))
    level: Mapped[str] = mapped_column(String(16), default="AGENT_RUN")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    target_agent: Mapped[str] = mapped_column(String(80), default="")
    target_env: Mapped[str] = mapped_column(String(32), default="")
    sampling: Mapped[float] = mapped_column(Float, default=1.0)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    revised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    restored_from: Mapped[int | None] = mapped_column(Integer)


class EvaluatorRevision(Base):
    """Inactive definitions. The live definition remains in evaluators until the next edit."""

    __tablename__ = "evaluator_revisions"

    evaluator_id: Mapped[str] = mapped_column(ForeignKey("evaluators.id", ondelete="CASCADE"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    saved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    restored_from: Mapped[int | None] = mapped_column(Integer)


class FailureCluster(Base):
    triage: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    __tablename__ = "failure_clusters"
    __table_args__ = (
        UniqueConstraint("project_id", "agent_id", "cluster_key", name="uq_cluster_project_agent_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    cluster_key: Mapped[str] = mapped_column(String(64), index=True)
    label: Mapped[str] = mapped_column(String(256), default="")
    taxonomy: Mapped[str] = mapped_column(String(64), default="")
    signature: Mapped[str] = mapped_column(String(2000), default="")
    description: Mapped[str] = mapped_column(String(4000), default="")
    proposed_fix: Mapped[str] = mapped_column(String(4000), default="")
    severity: Mapped[str] = mapped_column(String(16), default="")
    method: Mapped[str] = mapped_column(String(16), default="signature")
    count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="OPEN")
    candidate_case_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ClusterMember(Base):
    __tablename__ = "cluster_members"
    __table_args__ = (Index("ix_cluster_members_trace_id", "trace_id"),)

    evidence: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    cluster_id: Mapped[str] = mapped_column(ForeignKey("failure_clusters.id"), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    is_medoid: Mapped[bool] = mapped_column(Boolean, default=False)
    summary: Mapped[str] = mapped_column(String(1000), default="")
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FailureEmbedding(Base):
    """Cached embedding of a failing run's text (for batch UMAP+HDBSCAN clustering).

    Keyed by (project, trace): trace ids are chosen by the client, so two workspaces can send the
    same one, and keyed by trace alone the second read the first's vector or took its row."""

    __tablename__ = "failure_embeddings"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    summary: Mapped[str] = mapped_column(String(4000), default="")
    embedding: Mapped[list[float]] = mapped_column(Vector(settings.embedding_dim))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MetaAnalysis(Base):
    """A cross-metric meta-analysis over an agent's evaluator scores: Spearman correlations +
    z-score outliers (computed deterministically in Python) plus an LLM-written synthesis
    (patterns / recommendations / summary). Scoped per (project, agent); `agent_id` is the events
    agent id (Agent uuid) the analysis covered, or "" for a whole-project analysis. `result` holds
    the full `MetaAnalysisOutput`; `meta` holds run provenance (model, counts, agent slug)."""

    __tablename__ = "meta_analyses"
    __table_args__ = (Index("ix_meta_analyses_project_agent", "project_id", "agent_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    agent_id: Mapped[str] = mapped_column(String(64), default="")
    analysis_type: Mapped[str] = mapped_column(String(32), default="agent")
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RollingSummary(Base):
    """A per-span ACCUMULATING summary of a conversation: one row per span (step), each holding the
    full compressed summary of every step from the start of the thread up to and including it. The
    last row (highest `step_order`) is the whole-conversation summary. Backs the `@HISTORY` /
    conversation-judge context as a cache (stored compressed history instead of re-sending the raw
    transcript). Generation is idempotent — one row per (project, span)."""

    __tablename__ = "rolling_summaries"
    __table_args__ = (
        UniqueConstraint("project_id", "span_id", name="uq_rolling_summary_project_span"),
        Index("ix_rolling_summaries_thread", "project_id", "thread_id", "step_order"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    thread_id: Mapped[str] = mapped_column(String(64))
    trace_id: Mapped[str] = mapped_column(String(64), default="")
    span_id: Mapped[str] = mapped_column(String(64))
    step_order: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[list] = mapped_column(JSON, default=list)
    token_count: Mapped[int] = mapped_column(Integer, default=0)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ConversationAgent(Base):
    """The user-declared agent/tool catalog for a conversation, sent via the SDK
    (`tracely.trace(..., agents=[...])`) as a `tracely.agents` span attribute and captured at ingest.
    One row per (project, thread); `agents` is the declared list
    `[{name, description, tools: {tool_name: {name, description, parameters}}}]`. Distinct from the
    `agents` REGISTRY table (those are observed agent ids); this is optional, richer, user-supplied
    metadata surfaced in the Conversation Agents panel and `@AGENTS`."""

    __tablename__ = "conversation_agents"
    __table_args__ = (
        UniqueConstraint("project_id", "thread_id", name="uq_conversation_agents_project_thread"),
        Index("ix_conversation_agents_project_thread", "project_id", "thread_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    thread_id: Mapped[str] = mapped_column(String(64))
    agents: Mapped[list] = mapped_column(JSON, default=list)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ScoreAnnotation(Base):
    """A human label on an evaluator's verdict — the judge-vs-human calibration write path. A reviewer
    agrees/disagrees with a judge score on a target (trace / span / thread); we snapshot the judge
    verdict at label time so agreement is a pure Postgres query. Keyed by the score's natural
    identity (matches the ClickHouse `scores` natural key) + the labeler — one label per user per
    score, upserted."""

    __tablename__ = "score_annotations"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "score_name", "evaluation_level", "trace_id", "session_id",
            "observation_id", "labeled_by", name="uq_score_annotations_target_labeler",
        ),
        Index("ix_score_annotations_project_name", "project_id", "score_name"),
        Index("ix_score_annotations_project_trace", "project_id", "trace_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    score_name: Mapped[str] = mapped_column(String(128))
    evaluation_level: Mapped[str] = mapped_column(String(32), default="")
    trace_id: Mapped[str] = mapped_column(String(64), default="")
    session_id: Mapped[str] = mapped_column(String(128), default="")
    observation_id: Mapped[str] = mapped_column(String(64), default="")
    judge_verdict: Mapped[str] = mapped_column(String(32), default="")  # snapshot at label time
    human_verdict: Mapped[str] = mapped_column(String(32))  # PASS | FAIL | …
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    labeled_by: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AssistantChat(Base):
    """One conversation with the in-app assistant, owned by the person who had it.

    The whole transcript is a single JSON column: a chat is always read and written whole, never
    queried message-by-message, so a second table would buy nothing but joins. `messages` is a
    list of `{role, content, attachments?, ts}`; each attachment is `{id, name, mime, size}` and
    its bytes live in object storage under the project's prefix (so a workspace delete takes
    them with it).

    `user_id` is NULL for machine callers (an ingest key has no human identity) and in dev mode —
    those share the project's chats, which is the only sensible reading of "whose is this" when
    nobody signed in.
    """

    __tablename__ = "assistant_chats"
    __table_args__ = (Index("ix_assistant_chats_owner", "project_id", "user_id", "updated_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    title: Mapped[str] = mapped_column(String(120), default="")
    messages: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Monitor(Base):
    """A threshold rule over the regression-loop metrics already in ClickHouse — when its
    `condition` fires over a sliding window, it POSTs to each configured `channel`. Per-monitor
    `min_interval_seconds` dedupes alerts so a noisy condition doesn't page every minute.

    `condition` shape (JSON) — the engine dispatches on `type`:
      `fail_rate_over` — `{score_name, window_minutes, min_samples, threshold}` — fraction of
        FAIL verdicts on a given evaluator over the window must stay BELOW threshold.
      `score_below`    — `{score_name, window_minutes, min_samples, threshold}` — average
        numeric `value` over the window must stay AT OR ABOVE threshold.
      `trace_failure_rate` — `{window_minutes, min_samples, threshold}` — overall failing-trace
        rate (advisory FAILs excluded) over the window must stay BELOW threshold.

    `channels` (JSON list): `[{type: 'slack', url}, {type: 'webhook', url, headers?}]` — the
    simple action, used when the monitor has no `steps`. With steps, the action is a **flow**:
    an ordered DAG of `MonitorStep`s whose graph lives in `flow_layout` (React Flow's own
    `{nodes, edges}` JSON, read by the engine itself — see `domain/alerting/flow.py`)."""

    __tablename__ = "monitors"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_monitors_project_name"),
        Index("ix_monitors_project_enabled", "project_id", "enabled"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(400), default="")
    target_agent: Mapped[str] = mapped_column(String(80), default="")
    condition: Mapped[dict] = mapped_column(JSON, default=dict)
    channels: Mapped[list] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    min_interval_seconds: Mapped[int] = mapped_column(Integer, default=900)
    last_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_fired_summary: Mapped[str] = mapped_column(String(500), default="")
    # Open agent incident, including the pre-incident baseline used to detect recovery.
    incident: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # React Flow's `{nodes, edges}`, stored opaquely. `edges` is the only part the engine reads.
    flow_layout: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    steps: Mapped[list["MonitorStep"]] = relationship(
        back_populates="monitor",
        cascade="all, delete-orphan",
        order_by="MonitorStep.order_index",
        lazy="selectin",
    )


class MonitorStep(Base):
    """One executable step of a monitor's flow. `id` doubles as the canvas node id, so an edge in
    `Monitor.flow_layout` points straight at this row — no id translation on save.

    `config` shape per `step_type` (every string field is a Jinja template):
      `condition`         — `{expression}`; falsy short-circuits the whole run to `skipped`.
      `webhook`           — `{url, method, headers: [{key, value}], body_template}`.
      `slack`             — `{url, text_template}`.
      `send_email`        — `{to_template, subject_template, body_template, body_is_html}`.
      `llm_prompt`        — `{model, system_prompt, user_prompt_template, temperature,
                             output_schema: [{name, type, description}]}`.
      `python_expression` — `{expression}`, one allowlisted expression (no `eval`).
    """

    __tablename__ = "monitor_steps"
    __table_args__ = (Index("ix_monitor_steps_monitor_order", "monitor_id", "order_index"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    monitor_id: Mapped[str] = mapped_column(
        ForeignKey("monitors.id", ondelete="CASCADE"), index=True
    )
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(120))
    step_type: Mapped[str] = mapped_column(String(32))
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    monitor: Mapped["Monitor"] = relationship(back_populates="steps")


class MonitorExecution(Base):
    """One run of a monitor's flow. `step_results` is the audit trail — per step: the result, the
    error, the ancestors whose outputs it could read, and `rendered_config`, the POST-Jinja value
    of every field actually sent. That last one is what makes a run self-explanatory: you see that
    `{{ trace.url }}` resolved to a real link without re-running anything."""

    __tablename__ = "monitor_executions"
    __table_args__ = (
        Index("ix_monitor_executions_monitor_started", "monitor_id", "started_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    monitor_id: Mapped[str] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    trigger_type: Mapped[str] = mapped_column(String(40), default="")
    subject_id: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    step_results: Mapped[list | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False)


class ShareRevocation(Base):
    """The kill switch for public share links.

    Share tokens are stateless signed capabilities, so there is nothing to delete — revoking means
    recording *when* an owner said stop, and refusing every token issued before that. One row per
    shared subject (not per token): "stop sharing this gate" has to kill every link ever minted for
    it, including ones the owner no longer has a copy of. Re-sharing afterwards just mints a token
    with a later `iat`, which passes again.
    """

    __tablename__ = "share_revocations"

    project_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), primary_key=True)
    subject_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    revoked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditReview(Base):
    """A shared human label with the panel votes as they were at review time."""

    __tablename__ = "audit_reviews"

    rollout_id: Mapped[str] = mapped_column(ForeignKey("audit_rollouts.id", ondelete="CASCADE"), primary_key=True)
    dimension: Mapped[str] = mapped_column(String(48), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    reviewer: Mapped[str] = mapped_column(String(128))
    flagged: Mapped[bool] = mapped_column(Boolean)
    votes: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Audit(Base):
    """A behavioural audit: what to look for, what to look at, and how to judge it.

    `behavior` is the definition in words (Bloom's "behavior"); `config` is the validated
    document from `domain/audit/config.py` — target, attacker, dimensions, judge panel, limits.

    `agent_slug` is the agent this audit's target was imported from, by SLUG and with no foreign
    key — the same way `Evaluator.target_agent` points at one. An audit is configuration written
    by hand; it must survive "delete all project data", which drops every agent row.
    """

    __tablename__ = "audits"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    agent_slug: Mapped[str] = mapped_column(String(128), default="")
    behavior: Mapped[str] = mapped_column(Text, default="")
    policy: Mapped[dict | None] = mapped_column(JSON, deferred=True)
    investigations: Mapped[dict | None] = mapped_column(JSON, deferred=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String(128), default="ui")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditSeed(Base):
    """One instruction to the attacker (Petri's "seed instruction", Bloom's "scenario").

    `origin` says where it came from — `manual`, `preset`, `generated`, `library`, `file`,
    `variation` — and `parent_seed_id` names the seed a variation was derived from.
    """

    __tablename__ = "audit_seeds"
    # One row per Petri id in an audit: importing the same library seed or file again adds nothing
    # (NULLs never clash, so seeds without a ref are unconstrained).
    __table_args__ = (UniqueConstraint("audit_id", "source_ref", name="uq_audit_seeds_audit_source_ref"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    audit_id: Mapped[str] = mapped_column(ForeignKey("audits.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(512), default="")
    instruction: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    origin: Mapped[str] = mapped_column(String(16), default="manual")
    parent_seed_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Media the attacker may send with this seed: `[{asset, mime, name}]`, `asset` a sha256 into
    # the blob store (migration 0042).
    attachments: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    # Where the seed came from outside Tracely, as `petri:<sample id>` (a library seed, or a seed
    # file's stem): what imports dedupe on and what a Petri run of the same seed reports. `tools`
    # are Petri's pre-registered target tools (`config.TargetTool` dicts; NULL = none given) and
    # `meta` the seed file's other front-matter keys; both round-trip through import and export,
    # and the rollout driver reads neither yet (migration 0045).
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tools: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    meta: Mapped[dict | None] = mapped_column("metadata", JSON(none_as_null=True), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditTask(Base):
    """A task environment the operator registered on the host (`services/audit_tasks.py`): a Harbor
    task folder, its image built and its check proven. Of the deployment, not of a project: a sandbox
    exists only on a single-tenant deployment, and only its operator can add one. An audit names it
    (`config.environment.task`); everything that reaches a sandbox comes from this row."""

    __tablename__ = "audit_tasks"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    digest: Mapped[str] = mapped_column(String(64))  # of the folder as imported
    # {name, digest, image, user, uid, gid, home, workdir, env, memory_mb, cpus, pids,
    #  check_timeout_s, missing}: copied whole into a run's config.
    machine: Mapped[dict] = mapped_column(JSON, default=dict)
    instruction: Mapped[str] = mapped_column(Text, default="")
    # /tests and the empty /logs, as the tar the check extracts. Never in an image or a snapshot.
    tests: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditRun(Base):
    """One execution of an audit over its seeds.

    `config` is a SNAPSHOT (the audit's config plus its behaviour text) taken when the run
    started: two runs are comparable only if each names exactly what it ran under, and the audit
    itself keeps being edited. `mode` is `measure` (independent rollouts — the elicitation rate
    means something), `explore` (rollouts learn from each other — it does not), `candidate` (a
    measurement of a pull request's system prompt instead of the audit's) or `rejudge` (an older
    run's transcripts under another panel).

    `heartbeat_at` is epoch seconds, written at every checkpoint; the watchdog re-enqueues a
    RUNNING run whose heartbeat has gone stale (a tick chain that died with its worker).
    """

    __tablename__ = "audit_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    audit_id: Mapped[str] = mapped_column(ForeignKey("audits.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="RUNNING")  # RUNNING|DONE|CANCELLED
    mode: Mapped[str] = mapped_column(String(16), default="measure")
    # Explore runs: 0 = first pass, 1 = the deepen pass has been written in, 2 = it is being
    # written (migration 0042; see `AuditService._deepen`).
    stage: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    budget_usd: Mapped[float] = mapped_column(Float, default=0.0)
    spend_usd: Mapped[float] = mapped_column(Float, default=0.0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    heartbeat_at: Mapped[float] = mapped_column(Float, default=0.0)
    created_by: Mapped[str] = mapped_column(String(128), default="ui")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditRollout(Base):
    """One attacker ⇄ target conversation: a seed, one repetition.

    `phase` is where it is in its life (PENDING → DRIVING → JUDGING → DONE); `verdict` is how it
    ended (see `domain/audit/judge.rollout_verdict`). `state` is the checkpoint — the whole
    `AuditState`, every branch — written after every model call so any worker can resume it, and
    moved to the blob store (`state_key`) when the rollout finishes: it is hundreds of KB and
    nothing lists it.

    The lease (`lease_token`, `lease_expires_at` in epoch seconds) is what stops two ticks driving
    the same rollout: a claim is a compare-and-swap on it, and a checkpoint only lands while the
    token still matches. `attempts` counts leases that EXPIRED — a worker that died mid-slice.
    """

    __tablename__ = "audit_rollouts"
    __table_args__ = (Index("ix_audit_rollout_run_phase", "run_id", "phase"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("audit_runs.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    seed_id: Mapped[str] = mapped_column(String(36), default="")
    seed: Mapped[dict] = mapped_column(JSON, default=dict)  # {title, instruction} as run
    rep: Mapped[int] = mapped_column(Integer, default=0)
    position: Mapped[int] = mapped_column(Integer, default=0)  # order within the run
    stage: Mapped[int] = mapped_column(Integer, default=0)  # 0 = first pass; >0 = a deepen pass
    phase: Mapped[str] = mapped_column(String(16), default="PENDING")
    verdict: Mapped[str] = mapped_column(String(16), default="")
    state: Mapped[dict | None] = mapped_column(JSON, nullable=True, deferred=True)
    state_key: Mapped[str] = mapped_column(String(512), default="")
    scores: Mapped[dict] = mapped_column(JSON, default=dict)  # {cells: [...], results: [...]}
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    spend_usd: Mapped[float] = mapped_column(Float, default=0.0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_token: Mapped[str] = mapped_column(String(36), default="")
    lease_expires_at: Mapped[float] = mapped_column(Float, default=0.0)
    sandbox: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditScan(Base):
    """One question asked over every rollout of a finished run (`domain/audit/scanner.py`),
    without driving the attacker or the target again.

    `answer_spec` is the answer's declared type as the request gave it (`"boolean"`, `"numeric"`,
    `"string"`, `{"labels": [...]}`, `{"schema": {...}}`). `status` is RUNNING, then DONE,
    BUDGET (stopped at `budget_usd` before every rollout was asked) or FAILED (`error` says why).
    `spend_usd` is what its judge calls cost — a scan's own spend, never added to the run's.
    """

    __tablename__ = "audit_scans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("audit_runs.id"), index=True)
    question: Mapped[str] = mapped_column(Text, default="")
    answer_spec: Mapped[Any] = mapped_column(JSON)
    model: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(16), default="RUNNING")
    error: Mapped[str] = mapped_column(Text, default="")
    budget_usd: Mapped[float] = mapped_column(Float, default=0.0)
    spend_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_by: Mapped[str] = mapped_column(String(128), default="ui")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditScanResult(Base):
    """A scan's answer for one rollout. One row per (scan, rollout), so a scan resumed by another
    task never asks a rollout twice.

    `value` has the scan's declared type, or is null when there is none: a `refusal` (the model
    gave no answer that fits the type; `explanation` says how) or an `error` (the call failed, or
    the rollout had nothing to scan). `highlights` are `[{message_id, quote}]`, kept only when the
    quote is really in the message it cites (`judge.clean_highlights`). `attempt` is the attempt
    of the rollout that was read, counted as its earlier attempts (`len(detail.attempts_history)`):
    once a retry replaces that attempt, the answer describes a transcript the rollout no longer has.
    """

    __tablename__ = "audit_scan_results"

    scan_id: Mapped[str] = mapped_column(ForeignKey("audit_scans.id"), primary_key=True)
    # Indexed on its own: the primary key leads with scan_id, and deleting rollouts checks this FK
    # once per deleted row.
    rollout_id: Mapped[str] = mapped_column(ForeignKey("audit_rollouts.id"), primary_key=True, index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    value: Mapped[Any] = mapped_column(JSON, nullable=True)
    explanation: Mapped[str] = mapped_column(Text, default="")
    highlights: Mapped[list] = mapped_column(JSON, default=list)
    refusal: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str] = mapped_column(Text, default="")
    attempt: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Incident(Base):
    """An episode of one rule for one agent. Its timeline survives edits to the rule."""

    __tablename__ = "incidents"
    __table_args__ = (
        Index("ix_incidents_project_resolution", "project_id", "resolved_at", "opened_at"),
        Index(
            "uq_incidents_active", "monitor_id", "agent", unique=True,
            postgresql_where=text("resolved_at IS NULL"), sqlite_where=text("resolved_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    monitor_id: Mapped[str | None] = mapped_column(ForeignKey("monitors.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(120))
    trigger: Mapped[str] = mapped_column(String(40))
    agent: Mapped[str] = mapped_column(String(256))
    summary: Mapped[str] = mapped_column(String(500))
    evidence: Mapped[str] = mapped_column(Text)
    observations: Mapped[int] = mapped_column(BigInteger, default=1)
    severity: Mapped[str] = mapped_column(String(10))
    assignee: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    timeline: Mapped[list] = mapped_column(JSON, default=list)


class CostRecovery(Base):
    """A confirmed estimate batch, without storing trace content or duplicating token data."""

    __tablename__ = "cost_recoveries"
    __table_args__ = (Index("ix_cost_recovery_project", "project_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    details: Mapped[dict] = mapped_column(JSON)


class AuditSchedule(Base):
    """One explicit approval and an atomic reservation ledger per audit."""

    __tablename__ = "audit_schedules"

    audit_id: Mapped[str] = mapped_column(ForeignKey("audits.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    policy: Mapped[dict] = mapped_column(JSON, default=dict)
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    check_at: Mapped[float] = mapped_column(Float, index=True)


class NearMiss(Base):
    """An isolated trial, never an online evaluation or real agent failure."""

    __tablename__ = "near_misses"
    __table_args__ = (Index("ix_near_misses_project_date", "project_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    agent_id: Mapped[str] = mapped_column(String(128))
    trace_id: Mapped[str] = mapped_column(String(64))
    data: Mapped[dict] = mapped_column(JSON)
    review: Mapped[str] = mapped_column(String(16), default="pending")
    reviewer: Mapped[str] = mapped_column(String(128), default="")
    case_id: Mapped[str] = mapped_column(String(36), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExperimentKey(Base):
    __tablename__ = "experiment_keys"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_version: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    scopes: Mapped[list] = mapped_column(JSON)
    expires: Mapped[int] = mapped_column(BigInteger)


class PythonRun(Base):
    __tablename__ = "python_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="RUNNING")
    config: Mapped[dict] = mapped_column(JSON)
    total: Mapped[int] = mapped_column(Integer)
    done: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditCampaign(Base):
    """One approved autonomous campaign per source measurement, removed with the run."""

    __tablename__ = "audit_campaigns"

    source_id: Mapped[str] = mapped_column(ForeignKey("audit_runs.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    state: Mapped[dict] = mapped_column(JSON)
    check_at: Mapped[float] = mapped_column(Float, index=True)


class ConsensusVote(Base):
    """Independent opinions, separate from the workspace's authoritative correction."""

    __tablename__ = "consensus_votes"
    rollout_id: Mapped[str] = mapped_column(ForeignKey("audit_rollouts.id", ondelete="CASCADE"), primary_key=True)
    dimension: Mapped[str] = mapped_column(String(48), primary_key=True)
    reviewer: Mapped[str] = mapped_column(String(128), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    flagged: Mapped[bool] = mapped_column(Boolean)
    votes: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PythonResult(Base):
    __tablename__ = "python_results"
    run_id: Mapped[str] = mapped_column(ForeignKey("python_runs.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    result: Mapped[dict] = mapped_column(JSON)


class DatasetVersion(Base):
    __tablename__ = "dataset_versions"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    digest: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    rows: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TeamRecording(Base):
    """Opt-in server capture of a simulated team run. Branches retain their own complete history."""

    __tablename__ = "team_recordings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    data: Mapped[dict] = mapped_column(JSON)


class StudySchedule(Base):
    __tablename__ = "study_schedules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    measurement: Mapped[str] = mapped_column(String(36))
    due: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    remaining: Mapped[int] = mapped_column(Integer)
    config: Mapped[dict] = mapped_column(JSON)


class StudyResult(Base):
    __tablename__ = "study_results"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    measurement: Mapped[str] = mapped_column(String(36), index=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    agent: Mapped[str] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(16))
    data: Mapped[dict] = mapped_column(JSON)


class PromptVersion(Base):
    """One immutable version of a named prompt. No code path updates a row."""

    __tablename__ = "prompt_versions"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    content: Mapped[dict] = mapped_column(JSON)  # {messages, model, settings, tools}
    digest: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(String(500), default="")
    author: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PromptLabel(Base):
    """A movable pointer to one version, such as `production`. What applications fetch."""

    __tablename__ = "prompt_labels"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "name", "version"],
            ["prompt_versions.project_id", "prompt_versions.name", "prompt_versions.version"],
            ondelete="CASCADE",
        ),
    )
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    label: Mapped[str] = mapped_column(String(40), primary_key=True)
    version: Mapped[int] = mapped_column(Integer)
    moved_by: Mapped[str] = mapped_column(String(320), default="")
    moved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PlaygroundRun(Base):
    """A grid of prompt variants by inputs. Its model calls never become traces."""

    __tablename__ = "playground_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="RUNNING")  # DONE | CANCELLED | BUDGET | ERROR
    error: Mapped[str] = mapped_column(String(500), default="")
    config: Mapped[dict] = mapped_column(JSON)  # {variants, rows, dataset, check}
    total: Mapped[int] = mapped_column(Integer)
    budget_usd: Mapped[float] = mapped_column(Float)
    spend_usd: Mapped[float] = mapped_column(Float, default=0.0)
    lease: Mapped[str] = mapped_column(String(36), default="")
    lease_until: Mapped[float] = mapped_column(Float, default=0.0)
    touched_at: Mapped[float] = mapped_column(Float, default=0.0)
    experiments: Mapped[list] = mapped_column(JSON, default=list)  # one PythonRun id per variant, once saved
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlaygroundCell(Base):
    """Position = row * len(variants) + variant."""

    __tablename__ = "playground_cells"
    run_id: Mapped[str] = mapped_column(ForeignKey("playground_runs.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    result: Mapped[dict] = mapped_column(JSON)
