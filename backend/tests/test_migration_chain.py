"""The Alembic chain stays one line. Two branches that each add the next revision number merge
cleanly as files and then break `alembic upgrade` (duplicate id, or two heads) — this branch's
0044 and the model-catalog branch's 0044 would. Read as text: the header is a fixed format."""

from __future__ import annotations

import re
from pathlib import Path

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


def _chain() -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for f in sorted(VERSIONS.glob("*.py")):
        src = f.read_text()
        rev = re.search(r'^revision(?::[^=]+)?=\s*"([^"]+)"', src, re.M)
        down = re.search(r'^down_revision(?::[^=]+)?=\s*(None|"([^"]+)")', src, re.M)
        assert rev and down, f"{f.name}: no revision header"
        assert rev.group(1) not in out, f"revision {rev.group(1)} defined twice ({f.name})"
        out[rev.group(1)] = down.group(2)
    return out


def test_revisions_form_a_single_line():
    chain = _chain()
    parents = [p for p in chain.values() if p is not None]
    assert len(parents) == len(set(parents)), "two revisions share a parent (a branch)"
    heads = set(chain) - set(parents)
    assert len(heads) == 1, f"several heads: {sorted(heads)}"
    assert all(p in chain for p in parents), "a down_revision names a missing revision"
