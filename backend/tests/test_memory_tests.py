import pytest
from pydantic import ValidationError

from tracely.api.routers.memory_tests import Study, evaluate


def row(day, action="probe", account="Ada", field="city", **kw):
    return dict(day=day, action=action, account=account, field=field, **kw)


def run(*events):
    return evaluate(Study(retention_days=10, events=list(events)), "project")


def test_correct_leak_delete_retain():
    result = run(
        row(1, "remember", value="Paris"),
        row(2, reply="Paris"),
        row(3, "remember", value="Lyon"),
        row(4, reply="Paris"),
        row(5, account="Jo", reply="Lyon"),
        row(6, "forget"),
        row(7, reply="UNKNOWN"),
        row(9, "remember", value="Tokyo"),
        row(18, reply="Tokyo"),
        row(19, reply="Tokyo"),
    )
    assert result["status"] == "FAIL"
    assert [(c["category"], c["status"], c["source"]) for c in result["checks"]] == [
        ("Recall", "PASS", 0),
        ("Correction", "FAIL", 2),
        ("Isolation", "FAIL", 2),
        ("Deletion", "PASS", 5),
        ("Correction", "PASS", 7),
        ("Expiry", "FAIL", 7),
    ]


def test_no_vacuous_pass():
    start = row(1, "remember", value="Paris")
    for study in (
        [start],
        [row(1, reply="UNKNOWN")],
        [start, row(2)],
        [start, row(2, field="code", reply="UNKNOWN")],
        [row(1, "forget"), row(2, reply="UNKNOWN")],
    ):
        assert run(*study)["status"] == "UNKNOWN"
    assert (
        run(start, row(3, account="Jo", reply="UNKNOWN"), row(11, reply="UNKNOWN"))["status"]
        == "PASS"
    )


def test_invalid_transcripts():
    for study in (
        [],
        [row(2), row(1)],
        [row(1, "remember", value="UNKNOWN")],
        [row(1, reply=" ")],
        [row(1, "forget", value="X")],
    ):
        with pytest.raises(ValidationError):
            run(*study)
