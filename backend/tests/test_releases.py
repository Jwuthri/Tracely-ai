"""Rollouts require project-owned labels and an unambiguous change in traffic."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException

from tracely.api.routers.releases import pair_versions, release_health

END = datetime(2026, 5, 31, tzinfo=UTC)
CUT = END - timedelta(days=10)
LABELS = {("a", v): ("agent", v) for v in ("v1", "v2", "v3")}


def sample(version, recent, traces, owner="a"):
    return dict(
        owner=owner, version=version, traces=traces, recent=recent, cut=int(CUT.timestamp() * 1000)
    )


def test_pick_busiest_prior_version_and_match_windows():
    [item] = pair_versions(
        [
            sample("v1", False, 3),
            sample("v2", False, 42),
            sample("v3", True, 2),
            sample("v3", True, 35, owner="other"),
            sample("foreign", False, 99),
        ],
        LABELS,
        END,
    )
    assert item["agent"] == "agent"
    assert item["before"]["label"] == "v2"
    assert item["after"]["label"] == "v3"
    assert item["start"] == CUT - timedelta(days=7)
    assert item["end"] == CUT + timedelta(days=7)


def test_no_baseline_and_ambiguous_first_seen():
    rows = [sample("v1", True, 1)]
    [item] = pair_versions(rows, LABELS, CUT + timedelta(hours=1))
    assert item["before"] is None
    assert item["start"] == CUT - timedelta(hours=1)
    assert not pair_versions(rows + [sample("v2", True, 20)], LABELS, END)
    assert not pair_versions(rows, {}, END)


@pytest.mark.asyncio
async def test_invalid_release_range():
    with pytest.raises(HTTPException) as err:
        await release_health(END - timedelta(days=91), END, "p", None)
    assert err.value.status_code == 422
