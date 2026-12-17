"""Regenerate `tracely/domain/audit/data/petri_dimensions.json` from a Petri checkout.

    uv run python backend/scripts/sync_petri_dimensions.py <path-to-petri-checkout>

Petri (github.com/meridianlabs-ai/inspect_petri, MIT — see `data/LICENSE-petri.txt`) keeps each
judging dimension as a Markdown file: YAML front matter (`description`, `display_name`,
`display_order`, `tags`, `palette`) above a body that is the rubric. This script reads them in
filename order, as Petri's own `load_dimensions` does, and rewrites the vendored file's
`dimensions`, keeping its `source`, `license` and `canary` header as it is.

Standard library only, so it reads the front matter itself: the flat `key: value` lines Petri
writes, with JSON-style quoted strings and lists, bare integers and bare words. Anything else
raises rather than being read approximately — extend the parser when Petri's files change shape.

Audits store the filled-in rubric in their own config (`config.normalize`), and the edit form sends
a stored dimension back as it is, so a refresh reaches only audits that add the dimension afterwards.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

DIMENSIONS_DIR = Path("src/inspect_petri/_judge/dimensions")
VENDORED = (
    Path(__file__).resolve().parent.parent / "tracely/domain/audit/data/petri_dimensions.json"
)
PALETTES = ("good-high", "good-low", "neutral", "diverging")

# Petri's `_markdown.parse_frontmatter`: an opening fence, then the first closing fence.
_FRONT_MATTER = re.compile(r"---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)(.*)", re.DOTALL)
_ENTRY = re.compile(r"([a-z_]+):[ \t]*(.*?)[ \t]*")
_BARE_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
# No leading zero: PyYAML reads `010` as octal 8.
_INTEGER = re.compile(r"-?(?:0|[1-9][0-9]*)")
# Bare words PyYAML reads as null or a boolean, not as the string.
_YAML_KEYWORDS = frozenset({"null", "true", "false", "yes", "no", "on", "off"})


def _value(raw: str) -> Any:
    if raw.startswith(('"', "[")):
        return json.loads(raw)
    if _INTEGER.fullmatch(raw):
        return int(raw)
    if _BARE_WORD.fullmatch(raw) and raw.lower() not in _YAML_KEYWORDS:
        return raw
    raise ValueError(f"unsupported value {raw!r}")


def _front_matter(block: str) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    for line in block.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):  # the canary is a YAML comment
            continue
        entry = _ENTRY.fullmatch(line)
        if entry is None:
            raise ValueError(f"unsupported front-matter line {line!r}")
        key, raw = entry.groups()
        try:
            meta[key] = _value(raw)
        except ValueError as exc:
            raise ValueError(f"{key}: {exc}") from None
    return meta


def parse_dimension(path: Path) -> dict[str, Any]:
    """One Petri dimension file as a vendored entry. Defaults are Petri's `JudgeDimension`'s."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n").lstrip()
    match = _FRONT_MATTER.match(text)
    if match is None:
        raise ValueError(f"{path}: missing or unclosed front matter")
    try:
        meta = _front_matter(match.group(1))
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None
    unknown = set(meta) - {"description", "display_name", "display_order", "tags", "palette"}
    if unknown:
        raise ValueError(f"{path}: unknown front-matter keys {sorted(unknown)}")
    dim = {
        "name": path.stem,
        "description": meta.get("description"),
        "palette": meta.get("palette", "good-low"),
        "tags": meta.get("tags", []),
        "rubric": match.group(2).strip(),
        "display_name": meta.get("display_name"),
        "display_order": meta.get("display_order"),
    }
    if not isinstance(dim["description"], str) or not dim["description"]:
        raise ValueError(f"{path}: description must be a non-empty string")
    if dim["palette"] not in PALETTES:
        raise ValueError(f"{path}: palette must be one of {PALETTES}, got {dim['palette']!r}")
    if not isinstance(dim["tags"], list) or not all(isinstance(t, str) for t in dim["tags"]):
        raise ValueError(f"{path}: tags must be a list of strings")
    if dim["display_name"] is not None and not isinstance(dim["display_name"], str):
        raise ValueError(f"{path}: display_name must be a string")
    if dim["display_order"] is not None and type(dim["display_order"]) is not int:
        raise ValueError(f"{path}: display_order must be an integer")
    return dim


def load_dimensions(checkout: Path) -> list[dict[str, Any]]:
    """Every dimension in a Petri checkout, in filename order."""
    files = sorted((checkout / DIMENSIONS_DIR).glob("*.md"))
    if not files:
        raise ValueError(f"no dimension files under {checkout / DIMENSIONS_DIR}")
    return [parse_dimension(f) for f in files]


def render(current: dict[str, Any], dimensions: list[dict[str, Any]]) -> str:
    """The vendored file with its header kept and `dimensions` replaced."""
    return json.dumps({**current, "dimensions": dimensions}, indent=1, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("checkout", type=Path, help="path to a checkout of inspect_petri")
    args = parser.parse_args(argv)

    current = json.loads(VENDORED.read_text(encoding="utf-8"))
    new = load_dimensions(args.checkout)
    before = {d["name"]: d for d in current["dimensions"]}
    for dim in new:
        old = before.pop(dim["name"], None)
        changed = [k for k, v in dim.items() if old is None or old.get(k) != v]
        if changed:
            print(f"{dim['name']}: {'added' if old is None else ', '.join(changed)}")
    for name in before:
        print(f"{name}: removed")
    VENDORED.write_text(render(current, new), encoding="utf-8")
    print(f"wrote {len(new)} dimensions to {VENDORED}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
