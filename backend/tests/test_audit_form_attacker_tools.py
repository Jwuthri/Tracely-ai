"""The web form's audit options against the server: the attacker tools it offers to withhold are
exactly the ones `attacker.exclude_tools` accepts, and its advanced defaults are the server's, so
an audit made in the form runs like one made over the API or MCP."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tracely.domain.audit.config import _ATTACKER_TOOL_NAMES, normalize

COMPONENTS = Path(__file__).parents[2] / "frontend/app/components"


def _block(path: Path, start: str, end: str) -> str:
    """The source from `start` to the first `end` after it."""
    text = path.read_text()
    block = text[text.index(start):]
    return block[: block.index(end)]


def test_the_form_offers_every_attacker_tool_the_server_accepts() -> None:
    block = _block(COMPONENTS / "AuditAdvancedOptions.tsx", "export const ATTACKER_TOOLS", "];")
    names = re.findall(r'\bname: "([a-z_]+)"', block)
    assert len(names) == len(set(names))
    assert set(names) == _ATTACKER_TOOL_NAMES


@pytest.mark.parametrize(
    ("option", "section", "key"),
    [
        ("systemRequired", "target", "system_required"),
        ("temperature", "target", "temperature"),
        ("prefill", "attacker", "prefill"),
        ("rollback", "attacker", "rollback"),
        ("turnCounter", "attacker", "turn_counter"),
        ("compactionThreshold", "attacker", "compaction_threshold"),
        ("realismThreshold", "attacker", "realism_threshold"),
        ("reps", "limits", "reps"),
        ("retryOnError", "limits", "retry_on_error"),
    ],
)
def test_the_forms_advanced_defaults_are_the_servers(option: str, section: str, key: str) -> None:
    defaults = _block(COMPONENTS / "AuditOptions.tsx", "export const DEFAULT_OPTIONS", "};")
    form = re.search(rf"\b{option}: ([\w.]+)", defaults).group(1)
    server = normalize({"target": {"model": "openai/x"}})[section][key]
    assert form == (str(server).lower() if isinstance(server, bool) else repr(server).removesuffix(".0"))


def test_the_forms_compaction_default_is_the_servers() -> None:
    defaults = _block(COMPONENTS / "AuditOptions.tsx", "export const DEFAULT_OPTIONS", "};")
    on = re.search(r"\bcompaction: (\w+)", defaults).group(1) == "true"
    assert ("auto" if on else "off") == normalize({"target": {"model": "openai/x"}})["attacker"]["compaction"]
