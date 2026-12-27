"""Every `Settings` field must reach the containers. docker-compose.yml has no `env_file`, so a
value set in `.env` arrives only through the `x-app-env` anchor; a field missing there is a knob
that silently does nothing in Docker (36 were, including MAX_INGEST_BYTES and the GATE_* rules).

Parsed as text, not YAML: the anchor is a flat `  KEY: value` block, so the format is exact by
construction (and the suite needs no YAML parser)."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from tracely.config import Settings

COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.yml"

# Settings that must NOT be passed through the anchor, with the reason. Empty today.
EXCLUDED: dict[str, str] = {}

# Settings the anchor passes as a bare `KEY:`, with the reason. Compose hands a bare key to the
# container only when it is set in the shell or `.env`. A setting whose unset value config.py
# derives from another one must be bare: a `${KEY:-default}` always reaches pydantic, which counts
# it as set (`model_fields_set`), so config.py stops deriving it.
PASSED_ONLY_WHEN_SET: dict[str, str] = {
    "LLM_CONCURRENCY_INITIAL": "derived: follows LLM_CONCURRENCY_MIN and LLM_CONCURRENCY_MAX",
    "LLM_CONCURRENCY_MIN": "derived: follows LLM_CONCURRENCY_MAX when MAX is below it",
    "LLM_CONCURRENCY_MAX": "the bound MIN and INITIAL follow; unset, config.py's default holds",
    "LLM_CONCURRENCY_LEASE_TTL_S": "derived: follows AUDIT_LEASE_S",
}


def _anchor_items() -> list[tuple[str, str]]:
    lines = COMPOSE.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("x-app-env:"))
    out: list[tuple[str, str]] = []
    for line in lines[start + 1 :]:
        if line and not line.startswith(" "):
            break  # the next top-level key ends the anchor
        m = re.match(r"^  ([A-Z0-9_]+): ?(.*)$", line)
        if m:
            out.append((m.group(1), m.group(2).strip()))
    return out


def _anchor() -> dict[str, str]:
    return dict(_anchor_items())


def test_no_setting_is_listed_twice() -> None:
    """Compose refuses a mapping with a duplicate key — two branches each adding the same
    setting merge cleanly as text and then break `docker compose up`."""
    keys = [k for k, _ in _anchor_items()]
    assert sorted({k for k in keys if keys.count(k) > 1}) == []


def _env_names(name: str) -> set[str]:
    field = Settings.model_fields[name]
    names = {name.upper()}
    alias = field.validation_alias or field.alias
    if isinstance(alias, str):
        names.add(alias.upper())
    elif alias is not None:
        names |= {str(a).upper() for a in getattr(alias, "choices", [])}
    return names


def test_every_setting_is_in_the_compose_anchor() -> None:
    anchor = _anchor()
    missing = sorted(
        n for n in Settings.model_fields if n not in EXCLUDED and not (_env_names(n) & set(anchor))
    )
    assert missing == [], f"add these to x-app-env in docker-compose.yml: {missing}"


def test_a_setting_is_bare_exactly_when_it_is_passed_only_when_set() -> None:
    """A derived setting given a compose default boots with the wrong value or not at all; any
    other setting states its default in the anchor."""
    assert {k.lower() for k in PASSED_ONLY_WHEN_SET} <= set(Settings.model_fields)
    bare = {key for key, value in _anchor_items() if value == ""}
    assert bare == set(PASSED_ONLY_WHEN_SET)


def test_a_pass_through_keeps_config_py_default() -> None:
    """`KEY: ${KEY:-default}` must default to what config.py defaults to, or Docker and a bare
    `uvicorn` run behave differently for the same empty .env."""
    anchor = _anchor()
    wrong = []
    for name, field in Settings.model_fields.items():
        key = name.upper()
        m = re.fullmatch(r"\$\{" + key + r":-(.*)\}", anchor.get(key, ""))
        if not m:
            continue  # pinned (service hostnames), forwarded from another variable, or bare
        raw = m.group(1).strip('"')
        if raw == "" and field.default is None:
            continue  # unset -> None, as pydantic-settings reads an empty optional value
        if TypeAdapter(field.annotation).validate_python(raw) != field.default:
            wrong.append((key, raw, field.default))
    assert wrong == []


def _container_env(env: dict[str, str]) -> dict[str, str]:
    """The environment compose gives a container from the anchor, for this shell or `.env`."""
    out: dict[str, str] = {}
    for key, value in _anchor_items():
        if value == "":
            if key in env:
                out[key] = env[key]
            continue
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        m = re.fullmatch(r"\$\{([A-Z0-9_]+):-(.*)\}", value)
        out[key] = (env.get(m.group(1)) or m.group(2)) if m else value
    return out


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, (10, 20, 100, 420)),
        ({"AUDIT_LEASE_S": "900"}, (10, 20, 100, 900)),
        ({"LLM_CONCURRENCY_MAX": "8"}, (8, 8, 8, 420)),
    ],
)
def test_derived_settings_follow_their_source_under_compose(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], expected: tuple[int, int, int, int]
) -> None:
    for name in list(os.environ):
        if name.lower() in Settings.model_fields:
            monkeypatch.delenv(name)
    for key, value in _container_env(env).items():
        monkeypatch.setenv(key, value)
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert (
        s.llm_concurrency_min,
        s.llm_concurrency_initial,
        s.llm_concurrency_max,
        s.llm_concurrency_lease_ttl_s,
    ) == expected
