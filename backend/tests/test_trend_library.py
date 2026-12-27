"""Cross-workspace, permission, and exact time-window checks for Trends."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException

from tracely.api.trend_library import visible
from tracely.api.trend_window import bounds
from tracely.auth import Principal
from tracely.auth.tokens import issue_session
from tracely.infrastructure.db.models import Project


async def test_shared_library(client, session, make_workspace):
    project, member, _ = await make_workspace("workspace", "tk_one", "one@example.org", "MEMBER")
    mine = project.id
    other, _, _ = await make_workspace("other", "tk_two", "two@example.org")
    user_id = member.id

    async def apply(body, expected=mine, key=None):
        return await client.post("/api/trends/library", json=body, headers={
            "Authorization": f"Bearer {key or issue_session(user_id)}", "X-Expected-Project": expected,
        })

    note = {"label": "Launch", "date": "2026-01-01"}
    assert (await apply(note, other.id)).status_code == 409
    assert (await apply(note, key="tk_one")).status_code == 403
    for body in ({"label": " "}, {"label": "x", "date": "2026-02-30"},
                 {"label": "x", "href": "//example.org"}, {**note, "remove": "x"},
                 {"label": "x", "href": "/trends?project=x&view=costs"},
                 {"label": "x", "href": f"/trends?project={mine}&view=costs&debug=y"}):
        assert (await apply(body)).status_code == 422
    result = (await apply(note)).json()
    assert result["notes"][0]["can_delete"] and "author" not in result["notes"][0]
    view = {"label": "Latency", "href": f"/trends?project={mine}&view=performance&metric=p95&days=7"}
    result = (await apply(view)).json()
    assert result["views"][0]["href"] == view["href"]
    assert len(result["notes"]) == 1
    stored = (await session.get(Project, mine, populate_existing=True)).trend_library
    peer = Principal(mine, "peer", "MEMBER", "local")
    assert not visible(stored, peer)["notes"][0]["can_delete"]
    assert visible(stored, Principal(mine, "admin", "ADMIN", "local"))["notes"][0]["can_delete"]
    assert (await session.get(Project, other.id, populate_existing=True)).trend_library is None
    assert (await apply({"remove": "missing"})).status_code == 404
    removed = await apply({"remove": result["notes"][0]["id"]})
    assert removed.json() == {**result, "notes": []}


def test_exact_window_validates_both_ends():
    now = datetime.now(UTC)
    start = now - timedelta(days=90)
    assert bounds(start, now) == {"window": (start, now)}
    assert bounds(None, None) == {}
    for lo, hi in [(start, None), (None, now), (now, start), (now, now),
                   (start - timedelta(seconds=1), now), (now, now + timedelta(days=1)),
                   (start.replace(tzinfo=None), now)]:
        with pytest.raises(HTTPException):
            bounds(lo, hi)
