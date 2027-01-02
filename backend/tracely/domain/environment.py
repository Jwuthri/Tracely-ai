"""The names of a trace's environment (`env`), the axis alerts, gates and evaluators filter on."""

from __future__ import annotations

# Names Tracely acts on: `ci` traces are gate candidates, `demo`/`sample` traces are seeded data
# left out of production views. Only `tracely.env` may claim them.
RESERVED = frozenset({"ci", "demo", "sample"})


def canonical_env(name: str) -> str:
    """`name` trimmed, with every spelling of production as `prod`: production filters compare
    with `prod` exactly. Any other name is kept as written."""
    name = name.strip()
    return "prod" if name.lower() in ("prod", "production") else name
