"""Reads and writes of prompt versions, labels and playground grids. The `async` functions serve
the API; the plain ones serve the worker."""

from __future__ import annotations

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from tracely.infrastructure.db.models import PlaygroundCell, PlaygroundRun, PromptLabel, PromptVersion


async def prompts_list(s: AsyncSession, project_id: str):
    """One row per prompt: name, latest version, when it was saved."""
    v = PromptVersion
    return await s.execute(
        select(v.name, func.max(v.version).label("version"), func.max(v.created_at).label("updated_at"))
        .where(v.project_id == project_id)
        .group_by(v.name)
        .order_by(v.name)
    )


async def labels_list(s: AsyncSession, project_id: str, name: str | None = None):
    return await s.scalars(
        select(PromptLabel)
        .where(PromptLabel.project_id == project_id, PromptLabel.name == name if name else True)
        .order_by(PromptLabel.label)
    )


async def versions_list(s: AsyncSession, project_id: str, name: str):
    """Newest first, without the contents."""
    v = PromptVersion
    return await s.execute(
        select(v.version, v.note, v.author, v.created_at)
        .where(v.project_id == project_id, v.name == name)
        .order_by(v.version.desc())
    )


async def version_get(
    s: AsyncSession, project_id: str, name: str, *, version: int | None = None, label: str | None = None
) -> PromptVersion | None:
    """By number, by label, or the newest when neither is given."""
    v = PromptVersion
    q = select(v).where(v.project_id == project_id, v.name == name)
    if label is not None:
        q = q.join(
            PromptLabel,
            (PromptLabel.project_id == v.project_id)
            & (PromptLabel.name == v.name)
            & (PromptLabel.version == v.version),
        ).where(PromptLabel.label == label)
    elif version is not None:
        q = q.where(v.version == version)
    return await s.scalar(q.order_by(v.version.desc()).limit(1))


async def label_delete(s: AsyncSession, project_id: str, name: str, label: str) -> int:
    result = await s.execute(
        delete(PromptLabel).where(
            PromptLabel.project_id == project_id, PromptLabel.name == name, PromptLabel.label == label
        )
    )
    return result.rowcount


async def playground_get(
    s: AsyncSession, project_id: str, run_id: str, *, lock: bool = False
) -> PlaygroundRun | None:
    q = select(PlaygroundRun).where(PlaygroundRun.id == run_id, PlaygroundRun.project_id == project_id)
    return await s.scalar(q.with_for_update() if lock else q)


async def playground_cells(s: AsyncSession, run_id: str):
    c = PlaygroundCell
    return (await s.execute(select(c.position, c.result).where(c.run_id == run_id).order_by(c.position))).all()


async def playground_nudge(s: AsyncSession, run_id: str, *, now: float, stale_s: float) -> bool:
    """Claim the restart of a run nobody is working on. One caller wins per `stale_s`."""
    r = PlaygroundRun
    result = await s.execute(
        update(r)
        .where(r.id == run_id, r.status == "RUNNING", r.lease_until < now, r.touched_at < now - stale_s)
        .values(touched_at=now)
    )
    return result.rowcount == 1


def lease_claim(s: Session, run_id: str, token: str, *, now: float, lease_s: float) -> bool:
    r = PlaygroundRun
    return s.execute(
        update(r)
        .where(r.id == run_id, r.status == "RUNNING", r.lease_until < now)
        .values(lease=token, lease_until=now + lease_s, touched_at=now)
    ).rowcount == 1


def lease_update(s: Session, run_id: str, token: str, **values) -> bool:
    """Write to a run only while this worker still holds it."""
    r = PlaygroundRun
    return s.execute(update(r).where(r.id == run_id, r.lease == token).values(**values)).rowcount == 1


def positions_done(s: Session, run_id: str) -> set[int]:
    return set(s.scalars(select(PlaygroundCell.position).where(PlaygroundCell.run_id == run_id)))
