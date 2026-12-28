"""Editable scenario library. Workspace readers may open precise, immutable versions."""

from datetime import UTC, datetime
from typing import Annotated, Literal, Self
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from tracely.api.auth import require_user
from tracely.auth import Principal
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Incident
from tracely.infrastructure.db.scenario_library import LibraryVersion

router = APIRouter(prefix="/api/scenario-library")
PAGE_SIZE = 30


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Step(Strict):
    id: int = Field(ge=1, le=999999)
    tool: Literal[
        "Verify traveler",
        "Cancel ticket",
        "Get approval",
        "Refund",
        "Hold seat",
        "Charge",
        "Issue ticket",
        "Check ledger",
    ]
    when: Literal[
        "Always",
        "Above limit",
        "Within limit",
        "Uncertain payment",
        "No payment found",
        "Last step failed",
        "Travel desk only",
    ]
    fault: Literal["None", "Timeout before action", "Lost response", "Service offline"]
    allowed: bool
    delay: int = Field(ge=0, le=30000)


class Flow(Strict):
    version: int = Field(ge=1, le=1)
    goal: Literal["Cancel", "Book"]
    traveler: str = Field(min_length=1, max_length=48, pattern=r"^[^\x00-\x1f]+$")
    channel: Literal["Direct", "Travel desk"]
    amount: int = Field(ge=1, le=9999)
    limit: int = Field(ge=1, le=9998)
    seatTaken: bool
    deduplicate: bool
    steps: list[Step] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def valid_editor_data(self) -> Self:
        if not self.traveler.strip() or len(self.traveler.encode("utf-16-le")) > 96:
            raise ValueError("Enter a fictional traveler of at most 48 characters.")
        if len({s.id for s in self.steps}) != len(self.steps):
            raise ValueError("Each step needs a unique ID.")
        return self


class Save(Strict):
    project: str = Field(min_length=1, max_length=36)
    base: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")
    title: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f]+$")
    flow: Flow


def snapshot(row):
    return dict(id=row.id, series=row.series, revision=row.revision, title=row.title, flow=row.flow)


def lookup(s, project, key):
    item = s.scalar(
        select(LibraryVersion).where(
            LibraryVersion.project_id == project,
            LibraryVersion.id == key,
        )
    )
    if item is None:
        raise HTTPException(404, "Scenario version unavailable in this workspace.")
    return item


@router.get("")
def browse(
    page: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    pin: Annotated[str | None, Query(pattern=r"^[0-9a-f-]{36}$")] = None,
    caller: Principal = Depends(require_user),
):
    project = caller.project_id
    with SyncSessionLocal() as s:
        pinned = snapshot(lookup(s, project, pin)) if pin else None
        rows = s.scalars(
            select(LibraryVersion)
            .where(LibraryVersion.project_id == project)
            .order_by(LibraryVersion.created_at.desc(), LibraryVersion.id.desc())
            .offset(page * PAGE_SIZE)
            .limit(PAGE_SIZE + 1)
        ).all()
        incidents = s.execute(
            select(Incident.id, Incident.name, Incident.trigger, Incident.summary)
            .where(Incident.project_id == project, Incident.resolved_at.is_(None))
            .order_by(Incident.last_seen_at.desc(), Incident.id)
            .limit(10)
        )
        return dict(
            project=project,
            pinned=pinned,
            more=len(rows) > PAGE_SIZE,
            versions=[snapshot(r) for r in rows[:PAGE_SIZE]],
            incidents=[dict(i._mapping) for i in incidents],
        )


@router.post("")
def save(body: Save, caller: Principal = Depends(require_user)):
    if caller.project_id != body.project:
        raise HTTPException(409, "Workspace changed. Refresh before saving.")
    if not body.title.strip():
        raise HTTPException(422, "Name the scenario before saving.")
    with SyncSessionLocal() as s:
        parent = lookup(s, body.project, body.base) if body.base else None
        key = str(uuid4())
        row = LibraryVersion(
            id=key,
            project_id=body.project,
            series=parent.series if parent else key,
            revision=parent.revision + 1 if parent else 1,
            title=body.title.strip(),
            flow=body.flow.model_dump(),
            created_at=datetime.now(UTC),
        )
        s.add(row)
        result = snapshot(row)
        try:
            s.commit()
        except IntegrityError as exc:
            raise HTTPException(409, "A newer revision exists. Refresh or save a copy.") from exc
        return result
