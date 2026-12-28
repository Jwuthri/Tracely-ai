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


def test_autonomous_rounds(monkeypatch):
    import json
    from contextlib import nullcontext
    from types import SimpleNamespace
    from fastapi import HTTPException
    from tracely.api.routers import memory_tests as api

    monkeypatch.setattr(api.provider, "use_project_key", lambda project: nullcontext())
    monkeypatch.setattr(api.provider, "llm_enabled", lambda: True)
    monkeypatch.setattr(api.provider, "model_pricing", lambda m: (1, 1))
    calls = []

    def ask(messages, **kw):
        data = json.loads(messages[1]["content"])
        assert all(
            e["day"] <= data["queries"][0]["day"] and "reply" not in e for e in data["history"]
        )
        calls.append(data)
        return {"content": json.dumps(["UNKNOWN"] * len(data["queries"]))}

    monkeypatch.setattr(api.provider, "run_chat", ask)
    caller = SimpleNamespace(project_id="test")

    def run(**overrides):
        return api.simulate(
            api.Simulation(
                **dict(dict(model="test/agent", days=90, approve=True, budget=1), **overrides)
            ),
            caller,
        )

    for days in (7, 30, 90):
        study = api.generate(days)
        assert study.events[-1].day == days
        assert len(set(e.account for e in study.events)) == 10
        assert [c["category"] for c in api.evaluate(study, "p")["checks"]][::10] == [
            "Recall",
            "Correction",
            "Isolation",
            "Deletion",
            "Expiry",
        ]
    with pytest.raises(HTTPException):
        run(approve=False)
    with pytest.raises(HTTPException):
        run(replay=[0])
    assert run(budget=0.00001)["report"]["status"] == "UNKNOWN"
    assert not calls
    report = run()["report"]
    assert len(calls) == 5
    assert report["status"] == "FAIL"
    assert sum(c["status"] == "PASS" for c in report["checks"]) == 30
    replay = run(replay=[20], model="test/alternative")
    assert len(calls) == 6 and len(calls[-1]["queries"]) == 1
    assert len(replay["report"]["checks"]) == 1
    monkeypatch.setattr(api.provider, "run_chat", lambda *args, **kwargs: {"content": "[]"})
    assert run()["report"]["status"] == "UNKNOWN"
