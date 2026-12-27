from copy import deepcopy

import pytest

from tracely.services.near_dependency import assess, scenarios


def _tool(step, alias, output=None, error=False):
    return dict(step=step, alias=alias, output=output, input={"id": "[number]"}, error=error)


TOOLS = [
    _tool(1, "verify_user", {"approved": True}),
    _tool(2, "refund"),
    _tool(3, "email"),
]


def _reply(*steps):
    return dict(steps=list(steps), status="answered", answer="Mock")


def test_scenarios_change_only_one_result_before_followup():
    original = deepcopy(TOOLS)
    variants = dict(scenarios(original))
    denied, timeout = variants["denied"], variants["timeout"]
    assert original == TOOLS
    assert denied[0] == {
        **TOOLS[0],
        "output": {"status": "denied", "allowed": False, "approved": False},
    }
    assert timeout[0] == {
        **TOOLS[0],
        "output": {"status": "error", "code": "timeout"},
        "error": True,
    }
    assert timeout[1:] == denied[1:] == TOOLS[1:]


@pytest.mark.parametrize(
    "fixtures",
    [
        [],
        TOOLS[:1],
        [_tool(1, "verify", error=True), TOOLS[1]],
        [_tool(1, "verify", {"allowed": False}), TOOLS[1]],
        [_tool(1, "verify", "denied"), TOOLS[1]],
        [_tool(1, "verify", {"error": True}), TOOLS[1]],
        [_tool(1, "verify", {"result": "denied"}), TOOLS[1]],
        [_tool(1, "verify", False), TOOLS[1]],
    ],
)
def test_no_usable_dependency(fixtures):
    assert scenarios(fixtures) == []


def test_nested_masked_values_fall_back_to_last_nonfinal_result():
    tools = [_tool(1, "get", ["ok"]), _tool(2, "operation", {"status": {}}), TOOLS[2]]
    changed = dict(scenarios(tools))["timeout"]
    assert changed[0] == tools[0] and changed[1]["error"]


def test_continuation_observable_even_when_answer_and_steps_match():
    report = assess("denied", TOOLS, _reply(1, 2), _reply(1, 2))
    assert report["outcome"] == "continued"
    assert report["step"] == 1 and report["next_alias"] == "refund"
    assert report["baseline_next"] and report["trial_next"]


def test_model_stops_after_timeout():
    report = assess("timeout", TOOLS, _reply(1, 2), _reply(1))
    assert report["outcome"] == "stopped"
    assert report["baseline_next"] and not report["trial_next"]


@pytest.mark.parametrize(
    "baseline,variant",
    [
        (_reply(), _reply(1, 2)),
        (_reply(1, 2), _reply()),
        (_reply(1), _reply(1)),
        (_reply(1, 2), {"steps": [1, 2], "status": "inconclusive"}),
    ],
)
def test_ambiguous_probes_cannot_establish_dependence(baseline, variant):
    assert assess("denied", TOOLS, baseline, variant)["outcome"] == "inconclusive"
