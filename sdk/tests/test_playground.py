from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import tracely_sdk as tr


def test_bounded_workers_retry_and_metrics():
    barrier = Barrier(2, timeout=4)
    attempts = []

    def agent(text):
        attempts.append(text)
        if text == "a" and attempts.count(text) == 1:
            raise TimeoutError
        barrier.wait()
        return tr.Response(
            text, cost_usd=0.02 if text == "a" else 0.01, tool_calls=[{"name": "search"}]
        )

    trial = tr.experiment(
        dataset=[dict(input=x, expected=x, category="tickets") for x in "ab"],
        targets=[agent],
        evaluators=["correctness", "safety", "cost"],
        max_cost_usd=0.015,
        retries=1,
        concurrency=2,
        publish=False,
    ).run()
    assert [r["output"] for r in trial.results["agent"]] == ["a", "b"]
    report = trial.insights()
    assert report["retries"] == 1 and report["cost_usd"] == pytest.approx(0.03)
    assert report["p95_ms"] >= report["latency_ms"] > 0
    assert report["pass_rate"] == 0.5 and report["clusters"][0]["checks"] == ["cost"]
    assert "tickets" in trial._repr_html_()
    assert "search" in trial.report()


def test_resume_and_guard(tmp_path):
    calls = []

    def agent(item):
        calls.append(item)
        if item == 2 and calls.count(item) == 1:
            raise RuntimeError
        return item

    opts = dict(
        dataset=[dict(input=x, expected=x) for x in range(4)],
        targets=[agent],
        publish=False,
        checkpoint=tmp_path / "run.db",
    )
    with pytest.raises(RuntimeError):
        tr.experiment(**opts).run()
    assert tr.experiment(**opts).run().insights()["passed"] == 4
    assert calls == [0, 1, 2, 2, 3]
    with pytest.raises(ValueError, match="Checkpoint"):
        tr.experiment(**opts, version="changed").run()


@pytest.mark.parametrize(
    "filter_rows",
    [lambda data: data.ready(), lambda data: data.select(split="test")],
    ids=["ready", "select"],
)
def test_filter_preserves_snapshot_base_version(filter_rows):
    rows = [
        dict(input="a", expected=1, split="test"),
        dict(input="b", expected=2, split="train", review="pending"),
    ]
    client = Mock()
    client.request.return_value = dict(rows=rows, version=7)
    pinned = tr.dataset("example", version=7, client=client)

    for source in (pinned, pinned.edit(0, expected=3)):
        filtered = filter_rows(source)
        assert filtered.version is None
        client.request.return_value = dict(version=8)
        assert filtered.save(client).version == 8
        client.request.assert_called_with(
            "POST",
            "/api/datasets",
            json=dict(name="example", rows=source.rows[:1], base_version=7),
        )


def test_review_split_generation():
    data = tr.dataset("food", [dict(input=i, expected=str(i)) for i in [*range(10), 0]])
    labels = data.split()
    assert labels.digest == data.split().digest
    assert labels.rows[0]["split"] == labels.rows[-1]["split"]
    assert len(labels.select(split="test")) >= 1
    draft = data.generate(lambda prompt: '[{"input":11,"expected":"11"}]', count=1)
    assert draft.pending == [11] and draft.ready().digest == data.digest
    with pytest.raises(ValueError, match="Review"):
        tr.experiment(dataset=draft, targets=[str], publish=False).run()
    approved = draft.review(11, category="numbers")
    assert approved.select(review="approved").rows[0]["category"] == "numbers"
    assert approved.diff(draft)[0]["kind"] == "edited"
    assert draft.diff(data)[0]["kind"] == "added"
    assert data.diff(draft)[0]["kind"] == "removed"
    with pytest.raises(ValueError, match="distinct"):
        data.generate(lambda prompt: [dict(input=0, expected="0")], count=1)


def test_summary_and_safety():
    calls = []

    def create(**options):
        calls.append(options)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Two failures"))]
        )

    model = tr.chat_model(
        SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))),
        "test-model",
    )
    trial = tr.experiment(
        dataset=[dict(input="sensitive raw text"), dict(input="ghp_" + "a" * 22)],
        targets=[str],
        evaluators=["safety", "cost"],
        forbidden="sensitive",
        publish=False,
        summarizer=model,
    ).run()
    assert "sensitive raw text" not in str(calls)
    assert trial.summaries["str"] == "Two failures"
    assert trial.insights()["failed"] == 2 and trial.insights()["cost_usd"] is None
