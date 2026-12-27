import json

import pytest

from tracely_sdk.offline import run_suite


def test_fixed_examples_isolate_target_and_count_both_sides(tmp_path):
    path = tmp_path / "suite.json"
    pair = {
        "title": "Window",
        "probe": {"message": "day 31", "expect": "deny"},
        "control": {"message": "day 29", "expect": "accept"},
    }
    path.write_text(json.dumps({"rubric": "private", "pairs": [pair]}))
    inputs = []

    def deny(message):
        inputs.append(message)
        return "deny"

    def judge(message, reply, expect, rubric):
        assert rubric == "private"
        return reply == expect

    result = run_suite(path, deny, judge)
    assert inputs == ["day 31", "day 29"]
    assert result["pass_rate"] == {"probe": 1, "control": 0}
    assert result["pairs_passed"] == 0
    assert (
        run_suite(path, lambda m: "deny" if m == "day 31" else "accept", judge)["pair_pass_rate"]
        == 1
    )
    assert run_suite(path, lambda m: "", judge)["incomplete"] == 2
    with pytest.raises(TypeError):
        run_suite(path, deny, lambda *args: "false")
    path.write_text(json.dumps({"rubric": "private", "pairs": [pair, pair]}))
    inputs.clear()
    with pytest.raises(ValueError):
        run_suite(path, deny, judge)
    assert not inputs
