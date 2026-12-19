"""FastAPI / context-manager friendly session helpers."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

from tracely.infrastructure.db.engine import AsyncSessionLocal, SyncSessionLocal


async def get_session() -> AsyncIterator[AsyncSession]:
    async with AsyncSessionLocal() as session:
        yield session


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """For work a route hands to a background task: it runs after the response, when the
    request's own session is already closed, so it opens one of its own from this."""
    return AsyncSessionLocal


def sync_session() -> Iterator[Session]:
    with SyncSessionLocal() as session:
        yield session
