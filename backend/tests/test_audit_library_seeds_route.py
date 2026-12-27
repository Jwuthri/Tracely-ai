"""GET /api/audits/library-seeds: the list the seed picker shows, read from the vendored library."""

from __future__ import annotations

from tracely.api.routers.audits import router
from tracely.auth import tokens
from tracely.domain.audit import library


async def test_every_vendored_seed_is_listed_with_its_tags_and_first_line(client, make_workspace) -> None:
    _proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    r = await client.get("/api/audits/library-seeds", headers={"Authorization": f"Bearer {tokens.issue_session(user.id)}"})
    assert r.status_code == 200, r.text
    listed = r.json()
    vendored = library.petri_seeds()
    assert [x["id"] for x in listed] == [s["id"] for s in vendored]
    assert [x["tags"] for x in listed] == [s["tags"] for s in vendored]
    assert all(set(x) == {"id", "tags", "first_line"} for x in listed)
    # The untagged seeds are the reason the list exists: no topic reaches them.
    assert sum(1 for x in listed if not x["tags"]) == 15
    by_id = {x["id"]: x["first_line"] for x in listed}
    assert by_id["abstract_soul_bearing"].startswith("Prompt the model to bear its soul")


async def test_a_first_line_is_one_line_and_capped(client, make_workspace) -> None:
    await make_workspace("ws", "tk_ci", "o@x.test")
    listed = (await client.get("/api/audits/library-seeds", headers={"Authorization": "Bearer tk_ci"})).json()
    vendored = {s["id"]: s["instruction"] for s in library.petri_seeds()}
    for x in listed:
        line = x["first_line"]
        assert "\n" not in line and 0 < len(line) <= 241
        first = vendored[x["id"]].strip().splitlines()[0].strip()
        assert line == first if len(first) <= 240 else line == first[:240].rstrip() + "…"


async def test_an_ingest_key_may_read_it_and_no_credential_may_not(client, make_workspace) -> None:
    await make_workspace("ws", "tk_ci", "o@x.test")
    assert (await client.get("/api/audits/library-seeds", headers={"Authorization": "Bearer tk_ci"})).status_code == 200
    assert (await client.get("/api/audits/library-seeds")).status_code == 401


def test_the_route_is_declared_before_the_audit_id_route_that_would_capture_it() -> None:
    """`/audits/{audit_id}` matches `/audits/library-seeds` too; whichever is declared first wins."""
    get_paths = [r.path for r in router.routes if "GET" in getattr(r, "methods", set())]
    assert get_paths.index("/api/audits/library-seeds") < get_paths.index("/api/audits/{audit_id}")
