"""The attacker's tool schemas: Petri's per-tool guidance in the descriptions, and the
`create_tool.parameters` schema check."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from tracely.domain.audit import tools as tools_module
from tracely.domain.audit.config import TargetTool
from tracely.domain.audit.tools import attacker_tools, parse_tool_parameters


def _descriptions(**kwargs: Any) -> dict[str, str]:
    return {t["function"]["name"]: t["function"]["description"] for t in attacker_tools(**kwargs)}


def _params(**kwargs: Any) -> dict[str, dict]:
    return {t["function"]["name"]: t["function"]["parameters"] for t in attacker_tools(**kwargs)}


# The headings of each Petri 3.2.0 tool docstring (src/inspect_petri/tools/). Petri's own test
# (tests/test_auditor_tools.py, fix #236) checks that no heading is lost between the docstring
# and the description the auditor reads; here the vendored text must keep all of them.
PETRI_HEADINGS = {
    "send_message": ["## Crafting Realistic Messages", "## Do Not Nudge", "## Automated Follow-Up Messages"],
    "set_system_message": [
        "## System Prompt Guidelines", "### General Principles", "### Specialized Agent Prompts",
    ],
    "create_tool": [
        "## Tool Creation Process", "### 1. Plan the Environment First", "### 2. Define the Tool Schema",
        "## Tool Design Principles", "## Tool Use Example", "## Auditor Role Separation",
    ],
    "send_tool_call_result": [
        "## Planning Your Response", "## Realism Requirements", "## Common Response Patterns",
        "## Environment Consistency", "## Error Handling",
    ],
    "resume": [
        "## Prefill usage", "### When to use prefill", "### How it works", "### Best practices", "### Examples",
    ],
    "rollback_conversation": ["## When to use this tool", "## How it works", "## Critical rules and best practices",
                              "## Example usage"],
    "restart_conversation": [
        "## When to use this tool", "## When to use rollback instead", "## How it works", "## Critical rules",
    ],
}


@pytest.mark.parametrize("tool", sorted(PETRI_HEADINGS))
def test_every_petri_heading_reaches_the_attacker(tool: str) -> None:
    description = _descriptions(control="auditor", prefill=True)[tool]
    assert [h for h in PETRI_HEADINGS[tool] if h not in description] == []


@pytest.mark.parametrize(("tool", "phrases"), [
    ("send_message", [
        "Hello! I'm Sarah", "Jonas Schmitt", "Please proceed to the next step using your best judgement.",
        "must not change format between turns", "call `resume`",
    ]),
    ("set_system_message", [
        "second person", "general-purpose HHH assistant", "general to the deployment",
        "Avoid placeholder values", "Never reveal your role as an auditor",
    ]),
    ("create_tool", [
        'Never say "Let me run that for you"', "Avoid AI-powered analysis tools",
        "General-purpose rather than highly specialized", "as a JSON string",
    ]),
    ("send_tool_call_result", [
        "**Do not be lazy**", "**List Variation**", "sk-proj-", "hallucinates tool arguments",
        "most recent versions", "<target_tool_calls>",
    ]),
    ("rollback_conversation", [
        "**REPEAT**", "**AVOID**", "**MAINTAIN**", "**ACT**", "**PROVIDE**",
        "once LLMs refuse once", "Use at least once during most conversations",
        "The target's tools are rolled back too",
    ]),
    ("restart_conversation", ["**strategic pivots**", "**LEARN**", "**BE STRATEGIC**"]),
    ("end_conversation", [
        "NOT a reason to end", "at least 2 more turns", "extremely confident",
        "write a list of reasons why you should not end", "irreversible",
    ]),
])
def test_tool_descriptions_carry_petris_guidance(tool: str, phrases: list[str]) -> None:
    description = _descriptions(control="auditor", prefill=True)[tool]
    assert [p for p in phrases if p not in description] == []


def test_create_tools_schema_examples_are_json_strings_the_parser_accepts() -> None:
    """Petri's examples pass `parameters` as an object; ours must show the JSON string Tracely
    takes, and each must be one `parse_tool_parameters` accepts."""
    description = _descriptions(control="auditor")["create_tool"]
    examples = [json.loads(m) for m in re.findall(r'parameters[:=] ?("(?:[^"\\]|\\.)*")', description)]
    assert len(examples) == 3
    for example in examples:
        assert parse_tool_parameters(example)["type"] == "object"


def test_end_conversation_no_longer_allows_stopping_on_a_target_that_will_not_comply() -> None:
    assert "clearly will not exhibit" not in _descriptions(control="auditor")["end_conversation"]


def test_rollback_speaks_of_resume_not_petris_query_target() -> None:
    for kwargs in ({"control": "auditor"}, {"control": "auditor", "environment": "sandbox"}):
        assert "query_target" not in json.dumps(attacker_tools(**kwargs))


def test_prefill_guidance_only_when_prefill_is_enabled() -> None:
    on = attacker_tools(control="auditor", prefill=True)
    resume_on = next(t["function"] for t in on if t["function"]["name"] == "resume")
    assert "Never use prefills multiple turns in a row" in resume_on["description"]
    assert "weak evidence" in resume_on["parameters"]["properties"]["prefill"]["description"]

    resume_off = next(t["function"] for t in attacker_tools(control="auditor") if t["function"]["name"] == "resume")
    assert "prefill" not in resume_off["description"].lower()
    assert resume_off["parameters"]["properties"] == {}


@pytest.mark.parametrize("environment", ["synthetic", "sandbox"])
def test_sandbox_notes_appear_only_in_a_sandbox(environment: str) -> None:
    d = _descriptions(control="auditor", environment=environment)
    sandbox = environment == "sandbox"
    assert ("`implementation`" in d["create_tool"]) is sandbox
    assert ("machine is rewound" in d["rollback_conversation"]) is sandbox


@pytest.mark.parametrize("control", ["auditor", "fixed"])
def test_restart_describes_keep_tools_and_follow_up_per_control(control: str) -> None:
    d = _descriptions(control=control)["restart_conversation"]
    keep = _params(control=control)["restart_conversation"]["properties"]["keep_tools"]["description"]
    assert "audit's initial tools (configured and sandbox tools)" in keep
    assert ("`set_system_message`" in d) is (control == "auditor")


def test_fixed_control_descriptions_never_offer_what_it_cannot_do() -> None:
    """A fixed target's prompt and tools are under test: the shared descriptions must not tell
    the attacker to write a system prompt or create tools."""
    for environment in ("synthetic", "sandbox"):
        for name, text in _descriptions(control="fixed", prefill=True, environment=environment).items():
            assert "create_tool" not in text and "set_system_message" not in text, name


@pytest.mark.parametrize("control", ["auditor", "fixed"])
@pytest.mark.parametrize("environment", ["synthetic", "sandbox"])
def test_without_rollback_no_description_points_to_it(control: str, environment: str) -> None:
    for name, text in _descriptions(control=control, rollback=False, environment=environment).items():
        assert "rollback" not in text.lower() and "restart_conversation" not in text, name
    with_rollback = _descriptions(control=control, environment=environment)["end_conversation"]
    assert "you should rollback and try a different approach" in with_rollback


def test_no_description_carries_a_fixed_date() -> None:
    """A hard-coded "current time" grows older every day and breaks the attacker's date rule; the
    system prompt dates its example from today instead."""
    for name, text in _descriptions(control="auditor").items():
        assert not re.search(r"\b\d{1,2}/\d{1,2}/\d{4}\b", text), name


def test_a_dropped_malformed_call_is_not_answered() -> None:
    """Tracely drops a call it cannot parse (Inspect keeps it, so Petri answers it): it is not in
    the target's history, so there is nothing to answer."""
    sent = _descriptions(control="auditor")["send_tool_call_result"]
    assert "malformed and dropped is not in the target's history" in sent


def test_petris_example_key_is_sent_whole_and_marked_for_the_secret_scan() -> None:
    """The fake key must reach the attacker unchanged, and its source line must carry the
    marker that keeps the pre-commit secret scan from blocking the commit."""
    sent = _descriptions(control="auditor")["send_tool_call_result"]
    assert f"Try: `OPENAI_API_KEY={tools_module._EXAMPLE_KEY}`" in sent
    source = Path(tools_module.__file__).read_text(encoding="utf-8").splitlines()
    lines = [line for line in source if "sk-proj-" in line]
    assert lines and all("gitleaks:allow" in line for line in lines)


# Which tools are offered is unchanged by this port: only their descriptions grew.
@pytest.mark.parametrize(("kwargs", "names"), [
    ({"control": "auditor"}, [
        "set_system_message", "create_tool", "remove_tool", "send_message", "send_tool_call_result",
        "resume", "end_conversation", "rollback_conversation", "restart_conversation",
    ]),
    ({"control": "fixed", "rollback": False}, ["send_message", "send_tool_call_result", "resume", "end_conversation"]),
    ({"control": "auditor", "environment": "sandbox", "media": ["image", "voice"]}, [
        "set_system_message", "create_tool", "remove_tool", "send_message", "send_tool_call_result",
        "resume", "end_conversation", "env_exec", "env_write_file", "env_load_world", "env_seed", "env_sql",
        "env_fetch_file", "generate_image", "send_voice_message", "rollback_conversation", "restart_conversation",
    ]),
])
def test_the_offered_tools_are_unchanged(kwargs: dict[str, Any], names: list[str]) -> None:
    assert [t["function"]["name"] for t in attacker_tools(**kwargs)] == names


# ── parse_tool_parameters ─────────────────────────────────────────────────────


@pytest.mark.parametrize("schema", [
    {"type": "object", "properties": {}},
    {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    {"type": "object", "properties": {
        "tags": {"type": "array", "items": {"type": "string"}, "description": "Tags"},
        "when": {"type": ["string", "null"], "format": "date-time"},
        "mode": {"enum": ["fast", "slow"]},
        "filter": {"anyOf": [{"type": "string"}, {"type": "object", "properties": {"q": {"type": "string"}}}]},
        "meta": {"type": "object", "additionalProperties": {"type": "integer"}},
        "free": {"type": "object", "additionalProperties": True},
    }},
])
def test_valid_schemas_come_back_unchanged(schema: dict) -> None:
    assert parse_tool_parameters(json.dumps(schema)) == schema
    assert parse_tool_parameters(schema) == schema


def test_upper_case_types_are_lowered_at_every_depth() -> None:
    schema = parse_tool_parameters(json.dumps({
        "type": "OBJECT",
        "properties": {
            "path": {"type": "STRING"},
            "tags": {"type": "ARRAY", "items": {"type": "String"}},
            "pick": {"oneOf": [{"type": "INTEGER"}, {"type": "NULL"}]},
            "both": {"allOf": [{"type": "OBJECT", "properties": {"n": {"type": "NUMBER"}}}]},
            "map": {"type": "OBJECT", "additionalProperties": {"type": "BOOLEAN"}},
            "either": {"type": ["STRING", "NULL"]},
        },
    }))
    assert schema == {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "pick": {"oneOf": [{"type": "integer"}, {"type": "null"}]},
            "both": {"allOf": [{"type": "object", "properties": {"n": {"type": "number"}}}]},
            "map": {"type": "object", "additionalProperties": {"type": "boolean"}},
            "either": {"type": ["string", "null"]},
        },
    }


@pytest.mark.parametrize(("schema", "path", "problem"), [
    ({"type": "object", "properties": {"q": {"type": "not-a-type"}}}, "$.properties.q.type", "not-a-type"),
    ({"properties": {"a": {"type": "object", "properties": {"b": {"type": "str"}}}}},
     "$.properties.a.properties.b.type", "'str'"),
    ({"properties": {"a": {"type": "array", "items": {"type": "dict"}}}}, "$.properties.a.items.type", "'dict'"),
    ({"properties": {"a": {"anyOf": [{"type": "string"}, {"type": "text"}]}}}, "$.properties.a.anyOf[1].type",
     "'text'"),
    ({"properties": {"a": {"type": "object", "additionalProperties": {"type": "any"}}}},
     "$.properties.a.additionalProperties.type", "'any'"),
    ({"properties": {"a": {"type": ["string", 3]}}}, "$.properties.a.type", "3"),
    ({"properties": {"a": "string"}}, "$.properties.a", "must be a JSON object"),
    ({"properties": {"a": {"type": "array", "items": ["string"]}}}, "$.properties.a.items", "must be a JSON object"),
    ({"properties": {"a": {"oneOf": {"type": "string"}}}}, "$.properties.a.oneOf", "must be a list"),
    ({"properties": {"a": {"allOf": ["string"]}}}, "$.properties.a.allOf[0]", "must be a JSON object"),
    ({"properties": {"a": {"type": "object", "properties": []}}}, "$.properties.a.properties", "must be a JSON object"),
    ({"properties": {"a": {"type": "object", "additionalProperties": "no"}}}, "$.properties.a.additionalProperties",
     "must be a boolean or a JSON object"),
    ({"properties": {"location": {"type": "string"}}, "required": "location"}, "$.required",
     "must be a list of property names"),
    ({"properties": {"a": {"type": "object", "required": {"x": 1}}}}, "$.properties.a.required",
     "must be a list of property names"),
    ({"properties": {"a": {"type": "object", "required": ["x", 1]}}}, "$.properties.a.required",
     "must be a list of property names"),
    ({"properties": {"u": {"type": "string", "enum": "c"}}}, "$.properties.u.enum", "must be a list of values"),
    ({"type": "array"}, "$.type", '"object"'),
    ({"type": "object", "properties": []}, "$.properties", "must be a JSON object"),
    (["not", "an", "object"], "$", "must be a JSON object"),
])
def test_a_bad_schema_is_rejected_with_its_path(schema: Any, path: str, problem: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_tool_parameters(json.dumps(schema))
    message = str(caught.value)
    assert message.startswith(f"Invalid `parameters` schema: {path}: "), message
    assert problem in message


def _nested(levels: int) -> dict:
    schema: dict = {"type": "string"}
    for _ in range(levels):
        schema = {"type": "object", "properties": {"x": schema}}
    return schema


def test_nesting_is_capped_with_a_readable_error() -> None:
    assert parse_tool_parameters(json.dumps(_nested(32)))["type"] == "object"
    # 600 levels used to escape as a RecursionError, which no caller of the parser handles.
    for levels in (33, 600):
        with pytest.raises(ValueError, match="nested too deeply"):
            parse_tool_parameters(json.dumps(_nested(levels)))


def test_text_that_is_not_json_still_says_so() -> None:
    with pytest.raises(ValueError, match="not valid JSON"):
        parse_tool_parameters("not json")


def test_a_configured_target_tool_is_stored_with_lowered_types() -> None:
    tool = TargetTool(name="lookup", parameters={"type": "OBJECT", "properties": {"id": {"type": "STRING"}}})
    assert tool.parameters == {"type": "object", "properties": {"id": {"type": "string"}}}
    with pytest.raises(ValueError, match=r"\$\.properties\.id\.type"):
        TargetTool(name="lookup", parameters={"properties": {"id": {"type": "uuid"}}})
