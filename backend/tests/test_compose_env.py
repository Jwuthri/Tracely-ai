"""Every `Settings` field must reach the containers. docker-compose.yml has no `env_file`, so a
value set in `.env` arrives only through the `x-app-env` anchor; a field missing there is a knob
that silently does nothing in Docker (36 were, including MAX_INGEST_BYTES and the GATE_* rules).

Parsed as text, not YAML: the anchor is a flat `  KEY: value` block, so the format is exact by
construction (and the suite needs no YAML parser)."""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import TypeAdapter

from tracely.config import Settings

COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.yml"

# Settings that must NOT be passed through the anchor, with the reason. Empty today.
EXCLUDED: dict[str, str] = {}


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


def test_no_setting_is_listed_twice():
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


def test_every_setting_is_in_the_compose_anchor():
    anchor = _anchor()
    missing = sorted(
        n for n in Settings.model_fields if n not in EXCLUDED and not (_env_names(n) & set(anchor))
    )
    assert missing == [], f"add these to x-app-env in docker-compose.yml: {missing}"


def test_a_pass_through_keeps_config_py_default():
    """`KEY: ${KEY:-default}` must default to what config.py defaults to, or Docker and a bare
    `uvicorn` run behave differently for the same empty .env."""
    anchor = _anchor()
    wrong = []
    for name, field in Settings.model_fields.items():
        key = name.upper()
        m = re.fullmatch(r"\$\{" + key + r":-(.*)\}", anchor.get(key, ""))
        if not m:
            continue  # pinned on purpose (service hostnames) or forwarded from another variable
        raw = m.group(1).strip('"')
        if raw == "" and field.default is None:
            continue  # unset -> None, as pydantic-settings reads an empty optional value
        if TypeAdapter(field.annotation).validate_python(raw) != field.default:
            wrong.append((key, raw, field.default))
    assert wrong == []
