"""One workspace's monitor must never stop alerting for the others. The beat evaluates every
enabled monitor of every project in one loop; a rule saved with `threshold: "high"` raised in
`evaluate_condition`, ended the loop, and every later monitor in every project went unevaluated
on every tick."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from tracely.api.routers import monitors as mon_router
from tracely.services import monitoring_service as ms


@pytest.mark.parametrize(
    "cond",
    [
        {"type": "score_below", "score_name": "q", "threshold": "high"},
        {"type": "score_below", "score_name": "q", "threshold": "nan"},
        {"type": "fail_rate_over", "score_name": "q", "threshold": 0.2, "min_samples": "a few"},
        {"type": "trace_failure_rate", "threshold": 0.2, "window_minutes": "1h"},
    ],
)
def test_a_polled_rule_with_a_non_numeric_field_is_refused_at_save(cond):
    with pytest.raises(HTTPException) as e:
        mon_router._validate_condition(cond)
    assert e.value.status_code == 400


@pytest.mark.parametrize(
    "cond",
    [
        {"type": "score_below", "score_name": "q", "threshold": 0.6},
        {"type": "score_below", "score_name": "q", "threshold": "0.6"},
        {"type": "fail_rate_over", "score_name": "q", "threshold": 0, "min_samples": 5,
         "window_minutes": 30},
    ],
)
def test_numeric_rules_still_save(cond):
    mon_router._validate_condition(cond)


def _m(mid, project, cond):
    return SimpleNamespace(
        id=mid, project_id=project, name=mid, condition=cond, target_agent="",
        updated_at=None, incident=None, enabled=True,
        channels=[], steps=[], last_fired_at=None, last_evaluated_at=None,
        last_fired_summary="", min_interval_seconds=0, flow_layout=None,
    )


def test_one_broken_monitor_does_not_stop_the_others(monkeypatch):
    # stored before save-time validation existed
    bad = _m("bad", "tenant-A", {"type": "score_below", "score_name": "q", "threshold": "high"})
    good = _m("good", "tenant-B", {"type": "score_below", "score_name": "q", "threshold": 0.9})
    rollbacks: list[int] = []

    class _Session:
        def refresh(self, rule, *, with_for_update):
            assert with_for_update

        def commit(self):
            pass

        def rollback(self):
            rollbacks.append(1)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    async def samples(project_id, score_name, window, agent):
        return [{"verdict": "FAIL", "value": 0.1}] * 5

    sent: list[dict] = []
    monkeypatch.setattr(ms, "SyncSessionLocal", lambda: _Session())
    monkeypatch.setattr(ms.incidents, "observe", lambda *a, **kw: False)
    monkeypatch.setattr(ms.repo, "enabled_monitors_across_projects", lambda s: [bad, good])
    monkeypatch.setattr(ms.async_reader, "score_samples_in_window", samples)
    monkeypatch.setattr(
        ms, "dispatch_alert", lambda ch, **kw: sent.append(kw) or {"ok": 1, "fail": 0, "skipped": 0}
    )

    out = asyncio.run(ms.MonitoringService().evaluate_all())

    assert good.last_evaluated_at is not None and good.last_fired_at is not None
    assert [s["title"] for s in sent] == ["good fired"]
    assert {"id": "bad", "status": "error"} in out["results"]
    assert rollbacks == [1]
