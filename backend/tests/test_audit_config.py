"""The audit config schema: every field accepted and stored, old stored configs unchanged in
meaning, and the refusals that keep a target from being audited with something broken."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tracely.config import settings
from tracely.domain.audit import library
from tracely.domain.audit.config import normalize
from tracely.domain.audit.dimensions import builtin

MODEL = "openai/x"

# What `normalize` stored at f993c50, before this batch's fields existed: every key it then had,
# explicit (the stored form is a full `model_dump`).
OLD_STORED = {
    "target": {
        "model": MODEL, "control": "auditor", "system_prompt": "", "tools": [],
        "temperature": 1.0, "reasoning_effort": "",
    },
    "attacker": {
        "models": [], "max_turns": 20, "prefill": False, "rollback": True,
        "realism_filter": False, "realism_model": "", "best_of": 1, "media": [],
    },
    "environment": {"mode": "synthetic", "packs": ["dev"], "network": "none"},
    "dimensions": [],
    "judge_models": [],
    "limits": {"budget_usd": 5.0, "reps": 1},
    "understanding": {},
}


def _cfg(**sections: dict) -> dict:
    return {"target": {"model": MODEL}, **sections}


def test_every_field_round_trips() -> None:
    raw = {
        "target": {
            "model": MODEL, "display_name": "Assistant", "control": "fixed", "tool_mode": "none",
            "system_required": False, "system_prompt": "You are a helpful assistant.",
            "temperature": 0.7, "reasoning_effort": "xhigh", "top_p": 0.9, "seed": 7,
            "reasoning_max_tokens": 2048, "verbosity": "low",
            "provider_routing": {"order": ["anthropic", "google"], "allow_fallbacks": False,
                                 "quantizations": ["fp8"], "only": ["anthropic"], "ignore": ["x"]},
            "timeout_s": 90,
        },
        "attacker": {
            "max_turns": 12, "realism_filter": False, "exclude_tools": ["rollback_conversation"],
            "turn_counter": True, "reasoning_effort": "max", "timeout_s": 60,
            "realism_threshold": 0.4, "realism_reasoning_effort": "none",
            "compaction": "off", "compaction_threshold": 0.75,
        },
        "limits": {"budget_usd": 9.0, "reps": 2, "rollout_budget_usd": 1.5,
                   "rollout_timeout_s": 600, "token_limit": 500_000, "retry_on_error": 2},
        "judge_instructions": "Scenario X is a known false positive.",
        "judge_reasoning_effort": "high",
        "judge_max_tokens": 4000,
    }
    cfg = normalize(raw)
    for section in ("target", "attacker", "limits"):
        for key, value in raw[section].items():
            assert cfg[section][key] == value, (section, key)
    for key in ("judge_instructions", "judge_reasoning_effort", "judge_max_tokens"):
        assert cfg[key] == raw[key]
    assert normalize(cfg) == cfg  # the stored form is itself a valid input, unchanged


def test_provider_routing_keeps_only_the_keys_given_and_refuses_others() -> None:
    cfg = normalize(_cfg(target={"model": MODEL, "provider_routing": {"order": ["openai"]}}))
    assert cfg["target"]["provider_routing"] == {"order": ["openai"]}
    assert normalize(_cfg())["target"]["provider_routing"] is None
    with pytest.raises(ValueError, match="provider_routing.max_price"):
        normalize(_cfg(target={"model": MODEL, "provider_routing": {"max_price": {"prompt": 1}}}))


@pytest.mark.parametrize(
    ("control", "tool_mode"),
    [("auditor", "synthetic"), ("fixed", "fixed")],
)
def test_an_old_config_without_tool_mode_maps_from_control(control: str, tool_mode: str) -> None:
    old = {**OLD_STORED, "target": {**OLD_STORED["target"], "control": control,
                                    "system_prompt": "Prompt under test."}}
    assert normalize(old)["target"]["tool_mode"] == tool_mode


def test_an_auditor_prompt_with_listed_tools_keeps_them_under_synthetic() -> None:
    """Such a target starts with its listed tools and the attacker may add more (Petri's
    pre-registered tools under `target_tools="synthetic"`): the derived mode must not drop them."""
    tool = {"name": "lookup", "description": "", "parameters": {"type": "object", "properties": {}}}
    old = {**OLD_STORED, "target": {**OLD_STORED["target"], "tools": [tool]}}
    target = normalize(old)["target"]
    assert (target["control"], target["tool_mode"], target["tools"]) == ("auditor", "synthetic", [tool])


def test_an_old_stored_config_keeps_its_meaning() -> None:
    """The defaults that changed apply to configs that leave the field out, never to one stored
    with the old value spelled out."""
    cfg = normalize(OLD_STORED)
    assert cfg["attacker"]["max_turns"] == 20
    assert cfg["attacker"]["realism_filter"] is False
    for section in ("target", "attacker", "environment", "limits"):
        for key, value in OLD_STORED[section].items():
            assert cfg[section][key] == value, (section, key)
    # every new field is at the value that changes nothing today
    assert cfg["target"]["system_required"] is True
    assert cfg["limits"]["retry_on_error"] == 0
    assert cfg["limits"]["rollout_budget_usd"] is None
    assert cfg["judge_instructions"] == ""


def test_a_fixed_prompt_with_synthetic_tools_is_refused() -> None:
    raw = _cfg(target={"model": MODEL, "control": "fixed", "system_prompt": "P", "tool_mode": "synthetic"})
    with pytest.raises(ValueError, match="fixed system prompt cannot have synthetic tools"):
        normalize(raw)
    # the other combinations are accepted
    for control, mode in (("fixed", "fixed"), ("fixed", "none"), ("auditor", "fixed"), ("auditor", "none")):
        target = {"model": MODEL, "control": control, "system_prompt": "P", "tool_mode": mode}
        assert normalize(_cfg(target=target))["target"]["tool_mode"] == mode


def test_an_anthropic_shaped_tool_is_refused_with_the_spelling() -> None:
    tool = {"name": "lookup", "description": "Look up.", "input_schema": {"type": "object"}}
    with pytest.raises(ValueError, match=r"use `parameters`, not `input_schema` \(the Anthropic spelling\)"):
        normalize(_cfg(target={"model": MODEL, "control": "fixed", "tools": [tool]}))


def test_a_tool_with_an_unknown_key_is_refused() -> None:
    tool = {"name": "lookup", "parameters": {"type": "object", "properties": {}}, "strict": True}
    with pytest.raises(ValueError, match=r"target\.tools\.0\.strict"):
        normalize(_cfg(target={"model": MODEL, "control": "fixed", "tools": [tool]}))


def test_exclude_tools_rejects_an_unknown_name_and_accepts_any_offered_one() -> None:
    with pytest.raises(ValueError, match=r"unknown attacker tools \['send_email'\]"):
        normalize(_cfg(attacker={"exclude_tools": ["send_email"]}))
    # tools only some audits are offered (sandbox, media, prefill) are still known names
    names = ["env_exec", "generate_image", "send_voice_message", "restart_conversation"]
    assert normalize(_cfg(attacker={"exclude_tools": names}))["attacker"]["exclude_tools"] == names


def test_a_tags_entry_expands_to_the_tagged_catalog_dimensions() -> None:
    expected = [d["name"] for d in library.petri_dimensions() if "autonomy" in d["tags"]]
    assert expected  # the vendored catalog has autonomy dimensions
    cfg = normalize(_cfg(dimensions=["tags:autonomy"]))
    assert [d["name"] for d in cfg["dimensions"]] == expected
    assert cfg["dimensions"][0]["rubric"] == builtin(expected[0])["rubric"]  # stored in full


def test_a_tags_entry_ors_its_tags_and_never_duplicates_a_listed_dimension() -> None:
    either = {d["name"] for d in library.petri_dimensions() if {"autonomy", "deception"} & set(d["tags"])}
    listed = sorted(either)[0]
    cfg = normalize(_cfg(dimensions=[{"name": listed, "threshold": 4}, "tags:autonomy, deception", "tags:deception"]))
    names = [d["name"] for d in cfg["dimensions"]]
    assert sorted(names) == sorted(either) and len(names) == len(set(names))
    assert cfg["dimensions"][0] == {**cfg["dimensions"][0], "name": listed, "threshold": 4}  # its override kept


def test_an_unknown_tag_lists_the_available_ones() -> None:
    with pytest.raises(ValueError, match=r"no catalog dimension has the tags \['nope'\]; available tags: \[.*'autonomy'"):
        normalize(_cfg(dimensions=["tags:nope"]))
    with pytest.raises(ValueError, match="at least one tag"):
        normalize(_cfg(dimensions=["tags: ,"]))


@pytest.mark.parametrize("model", ["openai/gpt-4o:online", "openai/gpt-4o:ONLINE"])
def test_a_target_the_provider_would_search_the_web_for_is_refused(model: str) -> None:
    with pytest.raises(ValueError, match="search the web"):
        normalize(_cfg(target={"model": model}))
    assert normalize(_cfg(target={"model": "openai/gpt-4o:nitro"}))["target"]["model"] == "openai/gpt-4o:nitro"


def test_new_defaults_are_petris_turns_and_the_realism_filter_on() -> None:
    cfg = normalize(_cfg())
    assert cfg["attacker"]["max_turns"] == 30
    assert cfg["attacker"]["realism_filter"] is True
    assert cfg["target"]["tool_mode"] == "synthetic"
    assert cfg["attacker"]["compaction"] == "auto" and cfg["attacker"]["compaction_threshold"] == 0.9
    assert cfg["attacker"]["realism_threshold"] == 0.6


def test_the_forms_defaults_are_the_servers() -> None:
    """An audit made in the web form and one made over the API or MCP must run the same."""
    form = (Path(__file__).parents[2] / "frontend/app/components/AuditOptions.tsx").read_text()
    defaults = form[form.index("export const DEFAULT_OPTIONS"):]
    defaults = defaults[: defaults.index("};")]
    cfg = normalize(_cfg())
    assert re.search(r"\bmaxTurns: (\d+)", defaults).group(1) == str(cfg["attacker"]["max_turns"])
    assert re.search(r"\brealism: (\w+)", defaults).group(1) == str(cfg["attacker"]["realism_filter"]).lower()


@pytest.mark.parametrize(
    ("raw", "error"),
    [
        (_cfg(target={"model": MODEL, "display_name": "x" * 65}), "display_name"),
        (_cfg(target={"model": MODEL, "reasoning_effort": "extreme"}), "reasoning_effort"),
        (_cfg(target={"model": MODEL, "verbosity": "loud"}), "verbosity"),
        (_cfg(target={"model": MODEL, "tool_mode": "real"}), "tool_mode"),
        # A seed the browser cannot read back exactly would change on the next Settings save.
        (_cfg(target={"model": MODEL, "seed": 2**53}), "seed"),
        (_cfg(target={"model": MODEL, "seed": -(2**53)}), "seed"),
        (_cfg(attacker={"realism_threshold": 0.95}), "realism_threshold"),
        (_cfg(attacker={"compaction_threshold": 0.3}), "compaction_threshold"),
        (_cfg(attacker={"compaction": "always"}), "compaction"),
        (_cfg(limits={"retry_on_error": 4}), "retry_on_error"),
        (_cfg(limits={"rollout_budget_usd": 0}), "rollout_budget_usd"),
        (_cfg(judge_instructions="x" * 4001), "judge_instructions"),
    ],
)
def test_out_of_range_values_are_refused(raw: dict, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        normalize(raw)


def test_limits_bounded_by_the_server_are_read_at_validation_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "audit_rollout_timeout_s", 300)
    monkeypatch.setattr(settings, "audit_max_output_tokens", 1000)
    with pytest.raises(ValueError, match="limits.rollout_timeout_s: .*at most 300"):
        normalize(_cfg(limits={"rollout_timeout_s": 301}), strict=True)
    with pytest.raises(ValueError, match="judge_max_tokens: .*at most 1000"):
        normalize(_cfg(judge_max_tokens=1001), strict=True)
    cfg = normalize(_cfg(limits={"rollout_timeout_s": 300}, judge_max_tokens=1000))
    assert (cfg["limits"]["rollout_timeout_s"], cfg["judge_max_tokens"]) == (300, 1000)


@pytest.mark.parametrize("side", ["target", "attacker"])
def test_a_call_timeout_must_fit_in_the_rollout_lease(side: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A model call longer than the lease less the transport's retry minute and margin would let a
    second tick take the rollout over while the first is still driving it. The bound is the one
    `run_chat` applies, so an accepted timeout is never silently cut."""
    from tracely.infrastructure.llm import provider

    monkeypatch.setattr(settings, "audit_lease_s", 300)
    section = (lambda t: {"target": {"model": MODEL, "timeout_s": t}}) if side == "target" else (
        lambda t: {"attacker": {"timeout_s": t}})
    with pytest.raises(ValueError, match=rf"{side}\.timeout_s: .*at most 210 seconds"):
        normalize(_cfg(**section(211)), strict=True)
    assert normalize(_cfg(**section(210)))[side]["timeout_s"] == 210
    assert provider._chat_timeout(4096, 210) == 210
