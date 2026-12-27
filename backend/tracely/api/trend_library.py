"""Shared Trends items. Keep links relative, bounded, and scoped to the active project."""

from datetime import UTC, date, datetime
from urllib.parse import parse_qsl, urlencode
from uuid import uuid4

from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.api.auth import require_user
from tracely.auth import Principal
from tracely.infrastructure.db.models import Project
from tracely.infrastructure.db.session import get_session


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(default="", max_length=100)
    date: str | None = Field(default=None, max_length=10)
    href: str | None = Field(default=None, max_length=1024)
    remove: str | None = Field(default=None, max_length=36)


def _link(href: str, project: str) -> str:
    allowed = {"project", "view", "days", "metric", "day", "group", "offset", "start", "end", "asof"}
    pairs = parse_qsl(href.removeprefix("/trends?"), keep_blank_values=True)
    params = dict(pairs)
    if (
        not href.startswith("/trends?") or "#" in href or len(params) != len(pairs)
        or params.keys() - allowed or params.get("project") != project
        or params.get("view") not in ("overview", "performance", "costs")
    ):
        raise HTTPException(422, "Save a Trends link from this workspace.")
    return "/trends?" + urlencode(params)


def _editable(item: dict, caller: Principal) -> bool:
    return caller.role in ("ADMIN", "OWNER") or bool(caller.user_id and caller.user_id == item["author"])


def visible(library: dict | None, caller: Principal) -> dict:
    return {
        kind: [
            {**{k: v for k, v in entry.items() if k != "author"}, "can_delete": _editable(entry, caller)}
            for entry in (library or {}).get(kind, [])
        ]
        for kind in ("notes", "views")
    }


async def update(
    body: Change, x_expected_project: str = Header(),
    principal: Principal = Depends(require_user), session: AsyncSession = Depends(get_session),
) -> dict:
    if x_expected_project != principal.project_id:
        raise HTTPException(409, "Workspace changed. Reload this page.")
    project = await session.get(Project, principal.project_id, with_for_update=True, populate_existing=True)
    if project is None:
        raise HTTPException(404, "Workspace unavailable")
    library = dict(project.trend_library or {})
    if sum(v is not None for v in (body.remove, body.date, body.href)) != 1:
        raise HTTPException(422, "Choose one action.")
    if body.remove is not None:
        for kind, items in library.items():
            match = next((i for i in items if i["id"] == body.remove), None)
            if match:
                if not _editable(match, principal):
                    raise HTTPException(403, "Only the author or an admin can delete this item.")
                library[kind] = [i for i in items if i != match]
                break
        else:
            raise HTTPException(404, "Item no longer available")
    else:
        label = body.label.strip()
        if not label or not label.isprintable():
            raise HTTPException(422, "Enter a name.")
        item = {"label": label, "author": principal.user_id, "id": str(uuid4())}
        if body.href is not None:
            kind = "views"
            item["href"] = _link(body.href, project.id)
        else:
            kind = "notes"
            try:
                day = date.fromisoformat(body.date or "")
            except ValueError:
                raise HTTPException(422, "Select a valid date.") from None
            if day > datetime.now(UTC).date():
                raise HTTPException(422, "Select an existing day.")
            item["date"] = day.isoformat()
        items = library.get(kind, [])
        if len(items) >= (100 if kind == "views" else 500):
            raise HTTPException(422, "Remove an old item before adding another.")
        library[kind] = [item, *items]
    project.trend_library = library
    await session.commit()
    return visible(library, principal)
