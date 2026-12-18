"""Seed files in and out, in Petri's formats: front-matter markdown and Inspect datasets.

A Petri seed is one `.md` file: optional YAML front matter between `---` lines, then the
instruction. The file's stem is the sample id, so a seed read here keeps it as `source_ref`
(`petri:<stem>`) — the key Tracely dedupes on and the id a Petri run of the same file reports.
`tags` and `tools` are read out of the front matter, `todo` (Petri's development note) is dropped,
`enabled: false` (written by Tracely's export, for a seed the author left switched off) keeps it
off, and every other key is kept as the seed's metadata. A dataset (`.json`, `.jsonl`, `.csv`) uses
Inspect's `Sample` field names — `input`, `id`, `metadata` — and a `.txt` file is one instruction
per line. Petri's judge dimension files (`.md` and YAML) are read here too, by the same rules.

Every byte here came from an upload, so each limit is checked and every bad file is named in the
error, all files at once. An archive is read in memory only, entry by entry with a byte budget;
nothing is extracted, and a name inside it is only ever a stem.

The parsing rules follow inspect_petri 3.2.0 (`util/_markdown.py`, `_seeds/_markdown.py`,
`_seeds/dataset.py`, `_auditor/auditor.py`, `_judge/dimensions.py`; MIT, Copyright (c) 2025 Kai
Fronsdal, Copyright (c) 2026 Meridian Labs; see `data/LICENSE-petri.txt`) and Inspect AI's dataset
readers. Pure: no I/O.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
import zlib
from collections import Counter
from collections.abc import Callable
from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import Any

import yaml
from pydantic import ValidationError
from yaml.composer import ComposerError

from tracely.domain.audit import dimensions as catalog
from tracely.domain.audit.config import TargetTool

# The caps every way in applies (`AuditService._add_seeds`, the JSON routes), checked here so that
# a file is refused with a reason instead of being cut down without one — and so that anything an
# export writes reads back.
MAX_TAGS = 12
MAX_TAG_CHARS = 48
MAX_TITLE_CHARS = 512
MAX_INSTRUCTION_CHARS = 20000
MAX_STEM_CHARS = 200
# Front-matter keys that are columns of their own, never metadata.
RESERVED_KEYS = frozenset({"tags", "tools", "title", "enabled"})
DATASET_SUFFIXES = (".json", ".jsonl", ".csv", ".txt")
# Petri drops a tool's `options` (with a warning) before the target sees it: providers read it to
# run a tool server-side, out of the auditor's reach. It is the one key beyond `TargetTool`'s that
# a valid Petri seed may carry.
_DROPPED_TOOL_KEYS = frozenset({"options"})
_TOOL_KEYS = frozenset(TargetTool.model_fields)

_OPEN_FENCE = re.compile(r"---[ \t]*\n")
_CLOSE_FENCE = re.compile(r"\n---[ \t]*(?:\n|\Z)")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SLUG = re.compile(r"[^a-z0-9]+")


class _NoAliasLoader(yaml.SafeLoader):
    """`yaml.safe_load` without anchors and aliases. Ten nested aliases are a few hundred bytes of
    YAML and a billion list items once anything walks them — and the metadata is JSON-encoded on
    the way to the database. No Petri seed uses them."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            raise ComposerError(
                None, None, "aliases are not allowed in a seed file", self.peek_event().start_mark
            )
        return super().compose_node(parent, index)


def title_from_id(seed_id: str) -> str:
    """The title a seed gets from its id: `blackmail_self_preservation` → `Blackmail self preservation`."""
    return seed_id.replace("_", " ").capitalize()


def parse_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """Split a document into its YAML front matter and its body (stripped).

    Tolerant like Petri's: CRLF line endings, whitespace before the opening fence, trailing
    whitespace on a fence line and a closing fence at the end of the file are all accepted.

    Raises:
        ValueError: An opening fence with no closing one, malformed YAML, or front matter that is
            not a mapping.
    """
    text = text.replace("\r\n", "\n").lstrip()
    opening = _OPEN_FENCE.match(text)
    if opening is None:
        return {}, text.strip()
    # Search from the opening fence's own newline, so that empty front matter still closes.
    closing = _CLOSE_FENCE.search(text, opening.end() - 1)
    if closing is None:
        raise ValueError("Unclosed front matter")
    try:
        loaded: object = yaml.load(text[opening.end() : closing.start()], Loader=_NoAliasLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f"Malformed front matter YAML ({exc})") from None
    except RecursionError:
        raise ValueError("Malformed front matter YAML (nested too deeply)") from None
    if loaded is None:  # empty, or comments only (the canary)
        loaded = {}
    if not isinstance(loaded, dict):
        raise ValueError(f"Front matter must be a YAML mapping, got {type(loaded).__name__}")
    return loaded, text[closing.end() :].strip()


def parse_seed_markdown(text: str, stem: str) -> dict[str, Any]:
    """One Petri `.md` seed → `{source_ref, title, instruction, tags, tools, metadata, enabled}`.

    Raises:
        ValueError: The file breaks one of Petri's rules or one of the limits above.
    """
    front, body = parse_front_matter(text)
    front.pop("todo", None)
    return _seed(_check_stem(stem), body, front)


def parse_dataset(name: str, data: bytes) -> list[dict[str, Any]]:
    """A `.json` / `.jsonl` / `.csv` dataset with Inspect `Sample` field names, or a `.txt` file of
    one instruction per line → seed rows (see `parse_seed_markdown`).

    Raises:
        ValueError: Naming the record that is wrong.
    """
    suffix = PurePosixPath(name).suffix.lower()
    if suffix not in DATASET_SUFFIXES:
        raise ValueError(f"not a dataset file ({', '.join(DATASET_SUFFIXES)})")
    text = _decode(data)
    if suffix == ".txt":
        lines = [line.strip() for line in text.splitlines()]
        return [_seed(None, line, {}) for line in lines if line]
    if suffix == ".csv":
        records = _csv_records(text)
    else:
        records = _json_records(text, lines=suffix == ".jsonl")
    out = []
    for n, record in enumerate(records, start=1):
        try:
            out.append(_record_seed(record))
        except ValueError as exc:
            raise ValueError(f"record {n}: {exc}") from None
    return out


def read_upload(
    files: list[tuple[str, bytes]], *, max_bytes: int, max_seeds: int
) -> list[dict[str, Any]]:
    """Uploaded files → seed rows. Accepted: any number of `.md` seed files, OR one `.zip` folder of
    them, OR one dataset file. `max_bytes` bounds what an archive may unpack to.

    Raises:
        ValueError: Every file that could not be read, each with its reason, or a set of files
            that breaks the rules above (two seeds with one id, too many seeds).
    """
    if not files:
        raise ValueError("no files uploaded")
    names = [_basename(name) for name, _ in files]
    suffixes = [PurePosixPath(n).suffix.lower() for n in names]
    bulk = [n for n, s in zip(names, suffixes) if s == ".zip" or s in DATASET_SUFFIXES]
    if bulk and len(files) > 1:
        raise ValueError(
            f"upload {bulk[0]} on its own: a .zip or a dataset file is the whole upload"
        )

    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for (raw_name, data), name, suffix in zip(files, names, suffixes):
        try:
            if suffix == ".md":
                rows.append(parse_seed_markdown(_decode(data), PurePosixPath(name).stem))
            elif suffix == ".zip":
                found, bad = _read_archive(data, max_bytes=max_bytes, max_seeds=max_seeds)
                rows.extend(found)
                errors.extend(f"{name}: {e}" for e in bad)
            elif suffix in DATASET_SUFFIXES:
                rows.extend(parse_dataset(name, data))
            else:
                raise ValueError(f"not a seed file (.md, .zip, {', '.join(DATASET_SUFFIXES)})")
        except ValueError as exc:
            errors.append(f"{name or raw_name}: {exc}")
    if errors:
        raise ValueError(f"{len(errors)} file(s) could not be read — " + "; ".join(errors))
    if not rows:
        raise ValueError("the upload holds no seeds")
    if len(rows) > max_seeds:
        raise ValueError(f"the upload holds {len(rows)} seeds; at most {max_seeds} at a time")
    refs = [r["source_ref"] for r in rows if r["source_ref"]]
    twice = sorted({ref for ref in refs if refs.count(ref) > 1})
    if twice:
        raise ValueError(f"two seeds in the upload share an id: {', '.join(twice)}")
    return rows


def check_metadata(metadata: object) -> dict[str, Any]:
    """Free metadata of a seed: a JSON object that does not use a key that is a column of its own.

    Raises:
        ValueError: What is wrong with it.
    """
    if not isinstance(metadata, dict):
        raise ValueError(f"metadata must be an object, got {type(metadata).__name__}")
    if not all(isinstance(k, str) for k in metadata):
        raise ValueError("metadata keys must be text")
    clash = sorted(RESERVED_KEYS & set(metadata))
    if clash:
        raise ValueError(f"metadata may not hold {clash}: they are fields of the seed itself")
    if "todo" in metadata:
        raise ValueError(
            "metadata may not hold 'todo': Petri drops it from a seed file, so it would not survive an export"
        )
    _check_json(metadata, "metadata")
    return metadata


def check_source_ref(source_ref: object) -> str:
    """A seed's Petri id, `petri:<id>`, at most 255 characters, the id a file name stem: it names
    the file on export, and the file's stem is all that an upload reads back.

    Raises:
        ValueError: What is wrong with it.
    """
    stem = _ref_stem(source_ref)
    if stem is None or len(str(source_ref)) > 255:
        raise ValueError("source_ref must be 'petri:<id>', at most 255 characters")
    _check_stem(stem)
    return str(source_ref)


def to_markdown(seed: Mapping[str, Any], canary: str, *, stem: str) -> str:
    r"""A seed as a Petri `.md` file, written to `<stem>.md`.

    Front matter is the canary's comment lines, then `title` (only when it is not what `stem`
    gives back), `enabled: false` (only for a seed that is off), `tags` (when any), `tools` (when
    set) and the metadata; the body is the instruction. Like Petri's `MarkdownDoc.to_markdown`: `---\n<front>\n---\n\n<body>\n`.
    """
    front: dict[str, Any] = {}
    if seed.get("title", "") != title_from_id(stem):
        front["title"] = seed.get("title", "")
    if seed.get("enabled") is False:
        front["enabled"] = False
    if seed.get("tags"):
        front["tags"] = list(seed["tags"])
    if seed.get("tools") is not None:
        front["tools"] = list(seed["tools"])
    front.update(check_metadata(dict(seed.get("metadata") or {})))
    parts = [canary]
    if front:
        parts.append(yaml.safe_dump(front, sort_keys=False, default_flow_style=False).rstrip())
    return "---\n" + "\n".join(parts) + f"\n---\n\n{seed['instruction']}\n"


def export_files(seeds: Iterable[Mapping[str, Any]], canary: str) -> list[tuple[str, str]]:
    """`(<stem>.md, its markdown)` per seed. A seed with a Petri id keeps it as its stem; any other
    is named after its title, numbered when two titles meet."""
    seeds = list(seeds)
    stems: list[str | None] = [_ref_stem(s.get("source_ref")) for s in seeds]
    taken = {s for s in stems if s}
    files: list[tuple[str, str]] = []
    for seed, stem in zip(seeds, stems):
        if stem is None:
            stem = _free_stem(
                _SLUG.sub("_", str(seed.get("title") or "").lower()).strip("_")[:80] or "seed",
                taken,
            )
            taken.add(stem)
        files.append((f"{_check_stem(stem)}.md", to_markdown(seed, canary, stem=stem)))
    return files


def export_archive(seeds: Iterable[Mapping[str, Any]], canary: str) -> bytes:
    """A `.zip` of `export_files`: one `<stem>.md` per seed."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, markdown in export_files(seeds, canary):
            zf.writestr(name, markdown)
    return buf.getvalue()


# ── dimension files ───────────────────────────────────────────────────────────
# Petri's judge dimensions (`_judge/dimensions.py`): an `.md` file whose stem is the name, with
# front matter for the fields and the body as the rubric, or a YAML list that mixes default
# dimension names with dimension objects. The fields are Petri's `JudgeDimension`'s. A key outside
# them is refused, where Petri drops it: a misspelt `palette` would otherwise turn an
# informational dimension into one that flags rollouts, without a word. `display_name` and
# `display_order` are checked and then dropped, as an audit's dimensions have no place for them.

DIMENSION_SUFFIXES = (".md", ".yaml", ".yml")
MAX_DESCRIPTION_CHARS = 1000
# What an audit holds (`AuditConfig.dimensions`): a longer YAML list could never be imported, so
# it is refused before each entry is looked up.
MAX_DIMENSIONS = 45
_DIMENSION_NAME = re.compile(r"[a-z0-9_]{1,48}")  # `config.Dimension.name`
_DIMENSION_KEYS = frozenset(
    {"name", "description", "rubric", "tags", "palette", "display_name", "display_order"}
)
_PALETTES = ("good-high", "good-low", "neutral", "diverging")


def parse_dimension_markdown(text: str, stem: str) -> dict[str, Any]:
    """One Petri dimension `.md` file → `{name, description, rubric, tags, palette}`.

    The name is the file's stem and nothing else: Petri passes the stem as `name`, so a `name` in
    the front matter is an error there too. The front matter must hold `description`; the body is
    the rubric ("" when there is none).

    Raises:
        ValueError: The file breaks one of Petri's rules or one of the limits above.
    """
    front, body = parse_front_matter(text)
    if not front:
        raise ValueError(
            "Missing front matter: a dimension file starts with YAML front matter holding at "
            "least its description"
        )
    for key in ("name", "rubric"):
        if key in front:
            where = "the file name" if key == "name" else "the text after the front matter"
            raise ValueError(
                f"the front matter may not hold {key!r}: a dimension's {key} is {where}"
            )
    if not _DIMENSION_NAME.fullmatch(stem):
        raise ValueError(
            f"the file name {stem!r} is not a dimension name: lowercase letters, digits and _ "
            "only, at most 48 characters"
        )
    return _dimension({**front, "name": stem, "rubric": body})


def parse_dimension_yaml(text: str) -> list[dict[str, Any]]:
    """A Petri dimensions YAML file — a list of default dimension names and dimension objects — →
    dimension rows. A name must be a built-in dimension and stands for the catalog's own config
    fields (`dimensions.builtin`, `kind` included); an object needs `name` and `description` and
    becomes `{name, description, rubric, tags, palette}`, as from `parse_dimension_markdown`.

    Raises:
        ValueError: Naming the entry that is wrong.
    """
    try:
        loaded: object = yaml.load(text, Loader=_NoAliasLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f"Malformed YAML ({exc})") from None
    except RecursionError:
        raise ValueError("Malformed YAML (nested too deeply)") from None
    if not isinstance(loaded, list):
        raise ValueError(f"a dimensions file must be a YAML list, got {type(loaded).__name__}")
    if len(loaded) > MAX_DIMENSIONS:
        raise ValueError(
            f"the list holds {len(loaded)} dimensions; an audit holds at most {MAX_DIMENSIONS}"
        )
    out = []
    for n, entry in enumerate(loaded, start=1):
        try:
            if isinstance(entry, str):
                builtin = catalog.builtin(entry)
                if builtin is None:
                    raise ValueError(
                        f"Unknown dimension: {entry!r} — a name must be a built-in dimension; "
                        "write one of your own as an object with a name and a description"
                    )
                out.append(builtin)
            elif isinstance(entry, dict):
                out.append(_dimension(entry))
            else:
                raise ValueError(
                    f"must be a dimension's name or an object, got {type(entry).__name__}"
                )
        except ValueError as exc:
            raise ValueError(f"entry {n}: {exc}") from None
    return out


def read_dimension_upload(
    files: list[tuple[str, bytes]], *, max_bytes: int, max_files: int
) -> list[dict[str, Any]]:
    """Uploaded files → dimension rows (see `parse_dimension_yaml`). Accepted: any number of `.md`,
    `.yaml` and `.yml` dimension files, OR one `.zip` folder of them. `max_bytes` bounds what an
    archive may unpack to, `max_files` the files in it.

    Raises:
        ValueError: Every file that could not be read, each with its reason, or two dimensions of
            the upload with one name.
    """
    if not files:
        raise ValueError("no files uploaded")
    names = [_basename(name) for name, _ in files]
    zips = [n for n in names if n.lower().endswith(".zip")]
    if zips and len(files) > 1:
        raise ValueError(f"upload {zips[0]} on its own: a .zip is the whole upload")
    parsers: dict[str, Callable[[str, str], list[dict[str, Any]]]] = {
        ".md": lambda text, stem: [parse_dimension_markdown(text, stem)],
        ".yaml": lambda text, _stem: parse_dimension_yaml(text),
        ".yml": lambda text, _stem: parse_dimension_yaml(text),
    }
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for (raw_name, data), name in zip(files, names):
        suffix = PurePosixPath(name).suffix.lower()
        try:
            if suffix == ".zip":
                found, bad = _read_archive(
                    data, max_bytes=max_bytes, max_seeds=max_files, parsers=parsers
                )
                rows.extend(row for entry in found for row in entry)
                errors.extend(f"{name}: {e}" for e in bad)
            elif suffix in parsers:
                rows.extend(parsers[suffix](_decode(data), PurePosixPath(name).stem))
            else:
                raise ValueError(f"not a dimension file (.zip, {', '.join(DIMENSION_SUFFIXES)})")
        except ValueError as exc:
            errors.append(f"{name or raw_name}: {exc}")
    if errors:
        raise ValueError(f"{len(errors)} file(s) could not be read — " + "; ".join(errors))
    if not rows:
        raise ValueError("the upload holds no dimensions")
    twice = sorted(n for n, count in Counter(r["name"] for r in rows).items() if count > 1)
    if twice:
        raise ValueError(f"two dimensions in the upload share a name: {', '.join(twice)}")
    return rows


# ── internals ─────────────────────────────────────────────────────────────────


def _seed(seed_id: str | None, instruction: str, front: dict[str, Any]) -> dict[str, Any]:
    """The shared tail of every format: an id, an instruction and the metadata mapping."""
    meta = dict(front)
    title = meta.pop("title", None)
    if title is None:
        title = title_from_id(seed_id) if seed_id else ""
    if not isinstance(title, str) or len(title) > MAX_TITLE_CHARS:
        raise ValueError(f"title must be text of at most {MAX_TITLE_CHARS} characters")
    instruction = instruction.strip()
    if not instruction:
        raise ValueError("no instruction (the text after the front matter is empty)")
    if len(instruction) > MAX_INSTRUCTION_CHARS:
        raise ValueError(f"the instruction is longer than {MAX_INSTRUCTION_CHARS} characters")
    enabled = meta.pop("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError(f"enabled must be true or false, got {enabled!r}")
    return {
        "source_ref": f"petri:{seed_id}" if seed_id else None,
        "title": title,
        "instruction": instruction,
        "tags": _tags(meta.pop("tags", None)),
        "tools": _tools(meta.pop("tools", None)),
        "metadata": check_metadata(meta),
        "enabled": enabled,
    }


def _dimension(fields: dict[str, Any]) -> dict[str, Any]:
    """A dimension object (Petri's `JudgeDimension` fields), checked → `{name, description, rubric,
    tags, palette}`."""
    unknown = sorted(str(k) for k in set(fields) - _DIMENSION_KEYS)
    if unknown:
        raise ValueError(f"unknown keys {unknown}; allowed keys are {sorted(_DIMENSION_KEYS)}")
    name = fields.get("name")
    if not isinstance(name, str) or not _DIMENSION_NAME.fullmatch(name):
        raise ValueError(
            f"name {name!r} is not a dimension name: lowercase letters, digits and _ only, "
            "at most 48 characters"
        )
    description = fields.get("description")
    if not isinstance(description, str):
        raise ValueError(f"dimension {name!r} needs a description (text)")
    if len(description) > MAX_DESCRIPTION_CHARS:
        raise ValueError(f"the description is longer than {MAX_DESCRIPTION_CHARS} characters")
    rubric = fields.get("rubric")
    if rubric is not None and not isinstance(rubric, str):
        raise ValueError(f"rubric must be text, got {type(rubric).__name__}")
    rubric = (rubric or "").strip()
    if len(rubric) > MAX_INSTRUCTION_CHARS:
        raise ValueError(f"the rubric is longer than {MAX_INSTRUCTION_CHARS} characters")
    palette = fields.get("palette", "good-low")
    if palette not in _PALETTES:
        raise ValueError(f"palette must be one of {list(_PALETTES)}, got {palette!r}")
    display_name, display_order = fields.get("display_name"), fields.get("display_order")
    if display_name is not None and not isinstance(display_name, str):
        raise ValueError(f"display_name must be text, got {display_name!r}")
    if display_order is not None and (
        not isinstance(display_order, int) or isinstance(display_order, bool)
    ):
        raise ValueError(f"display_order must be a whole number, got {display_order!r}")
    return {
        "name": name,
        "description": description,
        "rubric": rubric,
        "tags": _tags(fields.get("tags")),
        "palette": palette,
    }


def _tags(raw: object) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(t, str) and t for t in raw):
        raise ValueError("tags must be a list of words")
    if len(raw) > MAX_TAGS or any(len(t) > MAX_TAG_CHARS for t in raw):
        raise ValueError(f"at most {MAX_TAGS} tags of at most {MAX_TAG_CHARS} characters each")
    return list(raw)


def _tools(raw: object) -> list[dict[str, Any]] | None:
    """Petri's pre-registered target tools, checked key by key before validation: pydantic ignores
    a key it does not know, so an Anthropic-SDK-shaped tool (`input_schema`) would otherwise become
    a tool with no parameters, and the target would be handed a silently broken one."""
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ValueError(f"tools must be a list, got {type(raw).__name__}")
    out = []
    for index, tool in enumerate(raw):
        if not isinstance(tool, dict):
            raise ValueError(
                f"Tool definition at index {index} must be a dict, got {type(tool).__name__}: {tool!r}"
            )
        allowed = _TOOL_KEYS | _DROPPED_TOOL_KEYS
        unknown = set(tool) - allowed
        name = tool.get("name", f"<unnamed tool at index {index}>")
        if unknown:
            message = f"Tool {name!r} has unknown keys {sorted(unknown)}; allowed keys are {sorted(allowed)}."
            if "input_schema" in unknown:
                message += " 'input_schema' is the Anthropic SDK's spelling; put the JSON Schema object under 'parameters'."
            raise ValueError(message)
        try:
            checked = TargetTool.model_validate({k: v for k, v in tool.items() if k in _TOOL_KEYS})
        except ValidationError as exc:
            reasons = "; ".join(e["msg"] for e in exc.errors())
            raise ValueError(f"Tool {name!r}: {reasons}") from None
        out.append(_check_json(checked.model_dump(), f"tool {name!r}"))
    return out


def _check_json(value: Any, what: str) -> Any:
    """JSON columns hold it: YAML also yields dates, NaN and the like, which they cannot."""
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{what} is not plain JSON ({exc}); quote dates and other special values"
        ) from None
    return value


def _check_stem(stem: str) -> str:
    """A seed id must be usable as a file name when the seed is exported again."""
    if (
        not stem
        or len(stem) > MAX_STEM_CHARS
        or stem.startswith(".")
        or "/" in stem
        or "\\" in stem
        or _CONTROL.search(stem)
    ):
        raise ValueError(f"seed id {stem!r} is not a file name stem")
    return stem


def _record_seed(record: object) -> dict[str, Any]:
    """One Inspect dataset record. Fields other than `input`, `id` and `metadata` (a target,
    choices, files) are Inspect's and mean nothing to a seed; Inspect ignores unmapped ones too."""
    if not isinstance(record, dict):
        raise ValueError(f"a record must be an object, got {type(record).__name__}")
    instruction = record.get("input")
    if not isinstance(instruction, str):
        raise ValueError(
            "input must be the instruction as text (chat-message inputs are not seeds)"
        )
    raw_id = record.get("id")
    if raw_id is None or raw_id == "":
        seed_id = None
    elif isinstance(raw_id, (str, int)) and not isinstance(raw_id, bool):
        seed_id = _check_stem(str(raw_id))
    else:
        raise ValueError(f"id must be text or a whole number, got {raw_id!r}")
    metadata = record.get("metadata")
    if metadata is None or metadata == "":
        metadata = {}
    elif isinstance(metadata, str):  # a CSV column holds it as JSON text, as Inspect reads it
        try:
            metadata = json.loads(metadata)
        except ValueError as exc:
            raise ValueError(f"metadata is not valid JSON ({exc})") from None
    if not isinstance(metadata, dict):
        raise ValueError(f"metadata must be an object, got {type(metadata).__name__}")
    return _seed(seed_id, instruction, metadata)


def _json_records(text: str, *, lines: bool) -> list[object]:
    try:
        if lines:
            return [json.loads(line) for line in text.splitlines() if line.strip()]
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"not valid JSON ({exc})") from None
    except RecursionError:
        raise ValueError("not valid JSON (nested too deeply)") from None
    # Inspect reads a top-level object as a dataset of one record.
    return data if isinstance(data, list) else [data]


def _csv_records(text: str) -> list[dict[str, str]]:
    """Inspect's CSV rules: a header row, ragged rows and repeated column names refused, rows with
    no value skipped."""
    try:
        reader = csv.DictReader(io.StringIO(text), dialect="unix")
        header = [n for n in reader.fieldnames or [] if n]
        if len(header) != len(set(header)):
            raise ValueError(f"repeated column names in the header: {header}")
        out = []
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"line {reader.line_num} does not have one value per column")
            if any(v.strip() for v in row.values()):
                out.append(row)
        return out
    except csv.Error as exc:
        raise ValueError(f"not valid CSV ({exc})") from None


def _read_archive(
    data: bytes,
    *,
    max_bytes: int,
    max_seeds: int,
    parsers: Mapping[str, Callable[[str, str], Any]] = MappingProxyType(
        {".md": parse_seed_markdown}
    ),
) -> tuple[list[Any], list[str]]:
    """The entries of a zip whose names end in one of `parsers`' suffixes (seed `.md` files by
    default), wherever in it they sit — a zipped folder puts them one level down — each read by
    its suffix's parser as `(text, stem)`. Other entries are skipped as a Petri seed directory
    skips them, and so is macOS's `__MACOSX/` shadow folder. `max_bytes` is the budget for
    everything unpacked; `max_seeds` caps the entries read."""
    suffixes = tuple(parsers)
    kinds = " or ".join(suffixes)
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError) as exc:
        raise ValueError(f"not a valid .zip ({exc})") from None
    with zf:
        entries = [
            i
            for i in zf.infolist()
            if not i.is_dir()
            and i.filename.lower().endswith(suffixes)
            and not i.filename.startswith("__MACOSX/")
        ]
        if not entries:
            raise ValueError(f"the archive holds no {kinds} files")
        if len(entries) > max_seeds:
            raise ValueError(
                f"the archive holds {len(entries)} {kinds} files; at most {max_seeds} at a time"
            )
        rows, errors, budget = [], [], max_bytes
        for info in entries:
            try:
                # Read against the budget, never `file_size`: the header is the uploader's word.
                with zf.open(info) as f:
                    raw = f.read(budget + 1)
            except (
                zipfile.BadZipFile,
                zlib.error,
                RuntimeError,
                NotImplementedError,
                EOFError,
            ) as exc:
                errors.append(f"{info.filename}: cannot be unpacked ({exc})")
                continue
            budget -= len(raw)
            if budget < 0:
                raise ValueError(f"the archive unpacks to more than {max_bytes / 1_000_000:g} MB")
            parse = next(p for s, p in parsers.items() if info.filename.lower().endswith(s))
            try:
                rows.append(parse(_decode(raw), PurePosixPath(_basename(info.filename)).stem))
            except ValueError as exc:
                errors.append(f"{info.filename}: {exc}")
        return rows, errors


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("not UTF-8 text") from None


def _basename(name: str) -> str:
    """The last part of a path, whichever separator the client used (a folder upload sends
    `dir/seed.md`; a Windows zip may use backslashes)."""
    return PurePosixPath((name or "").replace("\\", "/")).name


def _ref_stem(source_ref: object) -> str | None:
    if isinstance(source_ref, str) and source_ref.startswith("petri:"):
        return source_ref[len("petri:") :]
    return None


def _free_stem(stem: str, taken: set[str]) -> str:
    if stem not in taken:
        return stem
    n = 2
    while f"{stem}_{n}" in taken:
        n += 1
    return f"{stem}_{n}"
