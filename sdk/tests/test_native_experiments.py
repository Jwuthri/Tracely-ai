import asyncio
import sys
from types import SimpleNamespace

import pytest
import tracely_sdk as tr


@tr.evaluator
def exact(output, expected):
    return output == expected


def test_sources(tmp_path, monkeypatch):
    source = tmp_path / "support.csv"
    source.write_text('question,answer\n"a,b",yes\n')
    data = tr.dataset(source, input_key="question", expected_key="answer")
    data.rows[0]["expected"] = "mutated"
    data.export(tmp_path / "data.jsonl")
    assert tr.dataset(tmp_path / "data.jsonl").rows == [dict(input="a,b", expected="yes")]
    monkeypatch.setitem(
        sys.modules, "datasets", SimpleNamespace(load_dataset=lambda *a, **kw: data.rows)
    )
    assert tr.from_huggingface("sample", limit=1).digest == data.digest
    with pytest.raises(ValueError, match="Row 1"):
        tr.dataset([{"wrong": 1}])
    fake = SimpleNamespace(
        request=lambda *a: {"spans": [{"input": "test", "output": "wrong", "parent_span_id": ""}]}
    )
    assert tr.from_traces("review", {"trace": "ok"}, client=fake).rows == [
        dict(input="test", expected="ok")
    ]


def test_paired(monkeypatch):
    monkeypatch.delenv("TRACELY_KEY", raising=False)
    data = tr.dataset([dict(input=x, expected=x) for x in range(4)])

    @tr.evaluator(threshold=0.5)
    def enough(input, output, expected):
        return None if input == 3 else 0.8

    async def old(x):
        return -1 if x == 0 else x

    exp = tr.experiment("A <script>", data, [old, lambda x: -1 if x == 1 else x], [exact, enough])
    report = asyncio.run(exp.arun()).compare()
    assert report["fixed"] == report["regressed"] == report["ungraded"] == 1
    assert report["graded"] == 3 and report["delta"] == 0
    assert report["p_value"] == 1
    assert report["changes"][0]["evaluators"] == ["exact"]
    assert "<script>" not in exp.report()
    assert exp.url is None
    with pytest.raises(TypeError, match="bool"):
        tr.experiment("bad", data, [str], [lambda output: 1]).run()


def test_prompt_trials():
    train = tr.dataset([dict(input=1, expected=True)])

    def build(prompt):
        return lambda x: "verify" in prompt

    run = tr.experiment("dev", train, [build("base")], [exact], publish=False).run()
    with pytest.raises(ValueError, match="unseen"):
        run.improve("base", build, holdout=train)
    result = run.improve(
        "base", build, holdout=[dict(input=i, expected=True) for i in range(2, 12)]
    )
    assert result["recommended"] == "candidate 1"
    assert result["comparisons"]["candidate 1"]["p_value"] == pytest.approx(2 / 1024)
    assert run.improve("base", build, holdout=[dict(input=2, expected=True)])["recommended"] is None
