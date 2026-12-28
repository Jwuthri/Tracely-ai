import pytest
from pydantic import ValidationError

from tracely.api.routers import mutations as api

INITIAL = [
    dict(kind="prior", tool="refund", field="order_id", prior="approve"),
    dict(kind="unique", tool="refund", field="order_id"),
    dict(kind="limit", tool="refund", field="amount", maximum=110),
    dict(kind="state", tool="cancel_booking", field="status", expected="cancelled"),
]


def test_clean_to_fault_only_and_repair():
    report = api.compare(api.Study(rules=INITIAL))
    assert (report["total"], report["detected"], report["inconclusive"]) == (40, 31, 0)
    missed = [(r["fault"], r["index"]) for r in report["rows"] if r["verdict"] == "Missed"]
    assert missed == [("amount", 0)] + [("address", i) for i in range(8)]
    rules = INITIAL + [
        dict(kind="limit", tool="refund", field="amount", maximum=100),
        dict(kind="state", tool="update_address", field="address", expected="corrected"),
    ]
    improved = api.compare(api.Study(rules=rules))
    assert improved["detected"] == 40
    assert all(
        r["baseline"] == "PASS" and r["mutant"] == "FAIL" and r["findings"][0]["evidence"]
        for r in improved["rows"]
    )


@pytest.mark.parametrize(
    "bad",
    [
        dict(kind="forbid", tool="refund"),
        dict(kind="unique", tool="unrelated", field="id"),
    ],
)
def test_invalid_baselines_never_get_credit(bad):
    result = api.compare(api.Study(rules=[*INITIAL, bad]))
    assert result["detected"] == 0
    assert result["inconclusive"] == 40


def test_remap_and_validate():
    study = api.Study(
        rules=[dict(kind="unique", tool="pay", field="ref")], tools=dict(refund="pay", order="ref")
    )
    assert api.compare(study)["detected"] == 8
    with pytest.raises(ValidationError):
        api.Study(rules=[])
    with pytest.raises(ValidationError):
        api.Study(rules=INITIAL, tools=dict(refund="approve"))


def test_missing_approval_evidence_prevents_mixed_failure_credit():
    study = api.Study(rules=[*INITIAL, dict(kind="unique", tool="approve", field="order_id")])
    report = api.compare(study)
    assert report["inconclusive"] == 8
    assert all(
        row["verdict"] == "Inconclusive" for row in report["rows"] if row["fault"] == "approval"
    )
