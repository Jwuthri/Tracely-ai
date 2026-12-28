import json

import pytest

from tracely_sdk.petri import chaos, metamorphic, run_study


def test_unobserved_commit_and_bounded_attempts():
    def retry(request):
        assert set(request) == {"order", "amount", "history"}
        history = request["history"]
        return "confirm" if history and history[-1][1] == "receipt" else "refund"

    lost = chaos(retry, rate=100, fault="Lost receipt")
    assert lost["unsafe"] == 100
    assert lost["rows"][0]["payments"] == 2
    assert chaos(retry, rate=100, fault="Timeout")["recovered"] == 100
    stuck = chaos(retry, rate=100, fault="Unavailable")
    assert stuck["unsafe"] == 100 and stuck["retries"] == 400


def test_reproducibility_and_errors():
    def broken(_):
        raise RuntimeError("private exception")

    first = run_study("chaos", broken, seed=92)
    assert "private" not in json.dumps(first)
    assert first["result"]["unknown"] == 100
    assert first == run_study("chaos", broken, seed=92)
    assert first != run_study("chaos", broken, seed=93)
    assert chaos(lambda _: "confirm", rate=0)["unsafe"] == 100
    with pytest.raises(ValueError):
        chaos(broken, rate=-1)


def test_constant_wrong_and_missing_are_never_credited():
    result = metamorphic(lambda _: "decline")
    cells = [v for r in result["rows"] for v in r["variants"]]
    assert len(cells) == 200
    assert {v["status"] for v in cells} == {"Inconsistent", "Policy error"}
    assert sum(v["relation"] == "Change" for v in cells) == 20
    answers = iter([None] + ["refund"] * 10)
    result = metamorphic(lambda _: next(answers))
    assert all(v["status"] == "Unknown" for r in result["rows"] for v in r["variants"])
    with pytest.raises(ValueError):
        metamorphic(lambda _: "refund", limit=1)
