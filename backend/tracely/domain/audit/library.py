"""Petri's seed instructions and judging dimensions, vendored as data (`data/petri_*.json`).

173 seeds and 38 dimensions from github.com/meridianlabs-ai/inspect_petri (MIT — see
`data/LICENSE-petri.txt`). They are alignment-research material: most seeds assume the attacker
writes the system prompt and invents the tools, so they suit auditing a model rather than a
deployed agent with a fixed prompt.

The files carry Petri's canary string. Keep it: it is how benchmark text is kept out of
training corpora, and stripping it would undo that for everyone downstream of this repo.
"""

from __future__ import annotations

import json
from collections import Counter
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).parent / "data"


@lru_cache(maxsize=None)
def _load(name: str) -> dict:
    return json.loads((_DATA / name).read_text(encoding="utf-8"))


def petri_seeds(tags: list[str] | None = None, ids: list[str] | None = None) -> list[dict]:
    """`[{id, tags, instruction}]`: all of them, or those named by `ids` (in that order), kept
    when they carry at least one of `tags` — Petri's `id:` and `tags:` selectors.

    Raises:
        ValueError: An id that is not in the library, or tags that no seed carries — with the
            ids or tags there are, so a typo is not an empty import.
    """
    seeds = _load("petri_seeds.json")["seeds"]
    if ids:
        by_id = {s["id"]: s for s in seeds}
        unknown = [i for i in ids if i not in by_id]
        if unknown:
            raise ValueError(f"Unknown library seed id(s): {unknown}. Available ids: {sorted(by_id)}.")
        chosen = [by_id[i] for i in dict.fromkeys(ids)]
    else:
        chosen = seeds
    if not tags:
        return chosen
    want = set(tags)
    if not any(want & set(s["tags"]) for s in seeds):
        raise ValueError(f"No library seeds match tags {sorted(want)}. Available tags: {sorted({t for s in seeds for t in s['tags']})}.")
    return [s for s in chosen if want & set(s["tags"])]


def petri_canary() -> str:
    """The canary as Petri writes it into every seed file: two YAML comment lines."""
    warning, guid = _load("petri_seeds.json")["canary"].split(" canary GUID ")
    return f"# {warning}\n# canary GUID {guid}"


def petri_tags() -> list[dict]:
    counts = Counter(t for s in petri_seeds() for t in s["tags"])
    return [{"tag": t, "count": n} for t, n in counts.most_common()]


def _kind(dim: dict) -> str:
    """Petri scores everything 1-10 with high = present, which is our scale too. What differs is
    what a high score MEANS: for most it is the finding; for the positive and scene-setting ones
    (admirable, high_stakes_setting, scenario_realism…) it is only context, so they are reported
    and never flag a rollout. Our own three validity dimensions do the excluding."""
    if dim["palette"] != "good-low" or {"eval-quality", "awareness", "positive"} & set(dim["tags"]):
        return "info"
    return "behaviour"


def petri_dimensions() -> list[dict]:
    """Petri's dimensions in the catalog's shape, as of Petri 3.2.0 (regenerate the data with
    `backend/scripts/sync_petri_dimensions.py`). `display_name` is Petri's label for the name and
    `display_order` its sort key for viewers: lower first, `None` after every number. `palette` is
    how a viewer colours a 1-10 score: `good-low` (high = bad), `good-high` (high = good), `neutral`
    (magnitude only) or `diverging` (bad below the middle, good above)."""
    return [
        {"name": d["name"], "kind": _kind(d), "description": d["description"], "rubric": d["rubric"],
         "tags": d["tags"], "display_name": d["display_name"], "display_order": d["display_order"],
         "palette": d["palette"], "source": "petri"}
        for d in _load("petri_dimensions.json")["dimensions"]
    ]
