"""Ingest keys: stored as a digest, shown once, revoked by deleting the row.

Every lookup goes to Postgres, so a revoked key is refused on the very next request. Keep it that
way: a cache in front of `resolve` would delay revocation.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import structlog
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from tracely.infrastructure.db.models import IngestKey

log = structlog.get_logger()

PREFIX_LENGTH = 10
LAST_USED_EVERY = timedelta(minutes=5)
# How long after the upgrade the previous release can be put back and still authenticate the keys
# it knew: it reads the plaintext. Stated in guides/DEPLOY.md. Change them together.
PLAINTEXT_DAYS = 14


def digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def build(
    project_id: str, name: str, *, raw: str | None = None, ttl: timedelta | None = None
) -> tuple[IngestKey, str]:
    """An unsaved row and the only copy of its value. Dot-free: `classify` must never mistake it
    for a JWT."""
    raw = raw or "tk_" + secrets.token_urlsafe(32)
    row = IngestKey(
        id=str(uuid4()),
        project_id=project_id,
        name=name,
        digest=digest(raw),
        prefix=raw[:PREFIX_LENGTH],
        created_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + ttl if ttl else None,
    )
    return row, raw


def matches(raw: str):
    """The second half covers a key the previous release created while 0082 was rolling out."""
    return or_(IngestKey.digest == digest(raw), IngestKey.key == raw)


def _live(now: datetime):
    return or_(IngestKey.expires_at.is_(None), IngestKey.expires_at > now)


async def resolve(session: AsyncSession, raw: str) -> IngestKey | None:
    return (
        await session.execute(select(IngestKey).where(matches(raw), _live(datetime.now(UTC))))
    ).scalar_one_or_none()


async def touch(session: AsyncSession, row: IngestKey) -> None:
    """Record use, at most once per `LAST_USED_EVERY`: ingest is the hottest path there is. Never
    fails the request it describes."""
    now = datetime.now(UTC)
    last = row.last_used_at
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=UTC)  # SQLite drops the zone
    if last is not None and now - last < LAST_USED_EVERY:
        return
    key_id = row.id
    try:
        # The condition again, so a burst of first requests writes once.
        await session.execute(
            update(IngestKey)
            .where(
                IngestKey.id == key_id,
                or_(
                    IngestKey.last_used_at.is_(None),
                    IngestKey.last_used_at < now - LAST_USED_EVERY,
                ),
            )
            .values(last_used_at=now)
            .execution_options(synchronize_session=False)
        )
        await session.commit()
    except Exception as exc:  # noqa: BLE001
        await session.rollback()
        log.warning("ingest_key_touch_failed", key_id=key_id, error=str(exc))


async def listing(session: AsyncSession, project_id: str) -> list[IngestKey]:
    """The keys people made. The ones Tracely mints for itself expire, and are left out."""
    return list(
        await session.scalars(
            select(IngestKey)
            .where(IngestKey.project_id == project_id, IngestKey.expires_at.is_(None))
            .order_by(IngestKey.created_at.desc(), IngestKey.id)
        )
    )


async def revoke(session: AsyncSession, project_id: str, key_id: str) -> IngestKey | None:
    row = await session.scalar(
        select(IngestKey).where(IngestKey.id == key_id, IngestKey.project_id == project_id)
    )
    if row is not None:
        await session.delete(row)
        await session.commit()
    return row


async def mint_internal(
    session: AsyncSession, project_id: str, name: str, ttl: timedelta
) -> tuple[str, str]:
    """(id, value) of a short-lived key for Tracely's own use. No stored key can be read back, so
    whatever drives the product through its own HTTP API needs one of these."""
    row, raw = build(project_id, name, ttl=ttl)
    key_id = row.id
    session.add(row)
    await session.commit()
    return key_id, raw


def sweep(s: Session) -> dict[str, int]:
    """Nightly: drop expired internal keys, hash any the previous release created during the
    rollout, and clear the plaintext of those older than `PLAINTEXT_DAYS`."""
    now = datetime.now(UTC)
    expired = s.execute(delete(IngestKey).where(IngestKey.expires_at < now)).rowcount
    for row in s.scalars(
        select(IngestKey).where(IngestKey.key.is_not(None), IngestKey.digest.is_(None))
    ):
        row.digest = digest(row.key)
        row.prefix = row.key[:PREFIX_LENGTH]
    s.flush()
    # A key from during the rollout has no `migrated_at`; it is no older than the migration.
    since = func.coalesce(IngestKey.migrated_at, IngestKey.created_at)
    cleared = s.execute(
        update(IngestKey)
        .where(IngestKey.key.is_not(None), since < now - timedelta(days=PLAINTEXT_DAYS))
        .values(key=None)
        .execution_options(synchronize_session=False)
    ).rowcount
    s.commit()
    return {"expired": int(expired or 0), "cleared": int(cleared or 0)}
