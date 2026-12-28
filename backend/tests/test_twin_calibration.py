import os
from datetime import UTC, datetime, timedelta

import pytest
from test_span_store_pg import NOW, P, _span, store as store

from tracely.domain.twin_calibration import compare, summarize
from tracely.infrastructure.spans import production_signals, writer


def sample(**kw):
    return dict(tools=3, failed=1, **kw)


def test_sparse_and_zero_cost_and_invalid_inputs():
    first = [sample(elapsed=i, usd=0) for i in range(1, 20)]
    rows = first + [sample(elapsed=-1, usd=float("nan")), sample(elapsed=None, usd=0)]
    observed = summarize(rows)
    assert observed["cost"] == {"n": 20, "bins": [0] * 20}
    assert observed["latency"] == {"n": 19}
    assert observed["tools"] == 63 and observed["failed"] == 21


def test_calibration_preserves_p95_mean_and_filters_to_latest_new_deployment():
    now = datetime.now(UTC)
    cutoff = now - timedelta(hours=1)
    previous = dict(calibration=summarize([sample()]), captured=cutoff.isoformat())
    before = sample(started=cutoff, version_key="old")
    assert compare(previous, [before], now) is None
    recent = [
        sample(started=now.replace(tzinfo=None), version_key="secret", elapsed=i, usd=i / 100)
        for i in range(1, 24)
    ]
    others = [
        before,
        sample(started=now - timedelta(seconds=1), version_key="old"),
        sample(started=now + timedelta(seconds=1), version_key="future"),
        sample(started=now),
    ]
    result = compare(previous, recent + others, now)
    assert result["versioned"] and "secret" not in str(result)
    assert result["actual"]["traces"] == 23
    assert result["actual"]["latency"]["bins"][18] == 22
    assert sum(result["actual"]["cost"]["bins"]) / 20 == pytest.approx(0.12)
    assert result["forecast"] == previous["calibration"]
    assert compare(previous, [sample(started=now)], now)["versioned"] is False


@pytest.mark.skipif(not os.getenv("TRACELY_TEST_PG_URL"), reason="scratch PG not configured")
async def test_aggregate_fields_require_complete_telemetry(store, monkeypatch):
    monkeypatch.setattr(production_signals, "POSTGRES", True)
    end = NOW + timedelta(milliseconds=321)
    priced = dict(env="prod", model_id="example", cost_details={"reported": 0.01}, end_time=end)
    writer.insert_events(
        [
            _span("priced", "a", **priced),
            _span("partial", "b", **priced),
            _span("partial", "c", env="prod", model_id="example"),
            _span("fake", "d", **priced, metadata={"tracely.sample": "true"}),
        ]
    )
    rows = {
        r["trace_id"]: r
        for r in await production_signals.signals(P, ["priced", "partial", "fake"], timing=True)
    }
    assert set(rows) == {"priced", "partial"}
    assert rows["partial"]["usd"] is None and rows["partial"]["elapsed"] is None
    assert rows["priced"]["usd"] == pytest.approx(0.01)
    assert rows["priced"]["elapsed"] == 321
