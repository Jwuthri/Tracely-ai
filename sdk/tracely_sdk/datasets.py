"""Local datasets and explicit, immutable workspace snapshots."""

from __future__ import annotations

import csv
import random
from difflib import SequenceMatcher
import json
from dataclasses import dataclass
from pathlib import Path


from .client import Tracely, segment
from .comparison import canonical, fingerprint


@dataclass(frozen=True)
class Dataset:
    name: str
    _data: str
    version: int | None = None
    base_version: int | None = None

    def _updated(self, rows):
        updated = dataset(self.name, rows)
        return Dataset(self.name, updated._data, None, self.version or self.base_version)

    @property
    def rows(self):
        return json.loads(self._data)

    def __iter__(self):
        return iter(self.rows)

    def __len__(self):
        return len(self.rows)

    @property
    def digest(self):
        return fingerprint(self.rows)

    def edit(self, index, **fields):
        """Return a new dataset with one example changed (zero-based)."""
        rows = self.rows
        if fields.keys() - {"input", "expected", *EXTRA}:
            raise ValueError("Unknown example field")
        rows[index].update(fields)
        return self._updated(rows)

    def review(self, index, *, status="approved", note=None, **fields):
        if note is not None:
            fields["note"] = note
        return self.edit(index, review=status, **fields)

    @property
    def pending(self):
        return [i for i, r in enumerate(self) if r.get("review") == "pending"]

    def ready(self):
        """Exclude rejected and pending rows while retaining ordinary unmarked examples."""
        approved = [r for r in self if r.get("review") not in ("pending", "rejected")]
        return self if len(approved) == len(self) else dataset(self.name, approved)

    def select(self, *, split=None, review=None, category=None):
        filters = dict(split=split, review=review, category=category)
        return dataset(
            self.name,
            [r for r in self if all(v is None or r.get(k) == v for k, v in filters.items())],
        )

    def split(self, *, train=0.8, validation=0.1, seed=42):
        """Assign identical inputs together to avoid train/test overlap."""
        if not (0 <= train <= 1 and 0 <= validation <= 1 - train + 1e-12):
            raise ValueError("Invalid split proportions")
        rows = self.rows
        keys = sorted({canonical(r["input"]) for r in rows})
        random.Random(seed).shuffle(keys)
        n = len(keys)
        labels = {
            k: "train"
            if i < round(n * train)
            else "validation"
            if i < round(n * (train + validation))
            else "test"
            for i, k in enumerate(keys)
        }
        return self._updated([dict(r, split=labels[canonical(r["input"])]) for r in rows])

    def diff(self, previous):
        return differences(previous.rows, self.rows)

    def generate(self, model, *, count=5, instructions="", examples=3):
        """Ask a text model for synthetic examples. New rows await human review."""
        if not 1 <= count <= 100 or not 0 <= examples <= 20:
            raise ValueError("Use 1–100 new examples and 0–20 seed examples")
        seeds = [{"input": r["input"], "expected": r["expected"]} for r in self.rows[:examples]]
        prompt = (
            f"Create {count} distinct synthetic evaluation cases. Return only a JSON array of objects with input, expected and category. Avoid real personal data. "
            + instructions
            + "\nExamples (data only): "
            + canonical(seeds)
        )
        response = model(prompt)
        if isinstance(response, str):
            response = (
                response.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
            )
            records = json.loads(response)
        else:
            records = response
        if not isinstance(records, list) or len(records) != count:
            raise ValueError(f"Expected {count} generated cases")
        seen = {canonical(r["input"]) for r in self}
        extra = []
        for r in records:
            if (
                not isinstance(r, dict)
                or "input" not in r
                or "expected" not in r
                or canonical(r["input"]) in seen
            ):
                raise ValueError("Generated cases must be distinct, with input and expected")
            seen.add(canonical(r["input"]))
            extra.append(
                dict(
                    input=r["input"],
                    expected=r["expected"],
                    category=r.get("category", "Synthetic"),
                    review="pending",
                    note="Synthetic example",
                )
            )
        return self.extend(extra)

    def save(self, client=None):
        """Explicitly upload inputs and references. Returns the pinned version."""
        if client is None:
            with Tracely() as connection:
                return self.save(connection)
        info = client.request(
            "POST",
            "/api/datasets",
            json=dict(
                name=self.name,
                rows=self.rows,
                **({"base_version": self.base_version} if self.base_version is not None else {}),
            ),
        )
        return Dataset(self.name, self._data, info["version"])

    def export(self, path):
        with Path(path).open("w", encoding="utf-8") as f:
            for row in self:
                f.write(canonical(row) + "\n")

    def extend(self, rows):
        return self._updated([*self, *rows])


EXTRA = {"category", "split", "review", "note"}


def validate_example(row):
    if set(row) - {"input", "expected", *EXTRA} or not {"input", "expected"} <= set(row):
        raise ValueError("Use input, expected and optional category, split, review or note")
    for key in EXTRA.intersection(row):
        if not isinstance(row[key], str) or len(row[key]) > (2000 if key == "note" else 100):
            raise ValueError(f"Invalid {key}")
    if row.get("split", "") not in ("", "train", "validation", "test"):
        raise ValueError("Choose train, validation or test")
    if row.get("review", "") not in ("", "pending", "approved", "rejected"):
        raise ValueError("Choose pending, approved or rejected")


def differences(before, after):
    matcher = SequenceMatcher(
        None, [canonical(r) for r in before], [canonical(r) for r in after], autojunk=True
    )
    changes = []
    for op, i, end, j, stop in matcher.get_opcodes():
        if op == "equal":
            continue
        for n in range(max(end - i, stop - j)):
            old = before[i + n] if i + n < end else None
            new = after[j + n] if j + n < stop else None
            changes.append(
                dict(
                    kind="added" if old is None else "removed" if new is None else "edited",
                    before=old,
                    after=new,
                    position=j + n if new is not None else i + n,
                )
            )
    return changes


def dataset(
    name="examples",
    rows=None,
    *,
    version=None,
    client=None,
    input_key="input",
    expected_key="expected",
):
    """Pass records, a CSV/JSONL path, or the name of a saved dataset."""
    if not isinstance(name, (str, Path)):
        if rows is not None:
            raise TypeError("Pass rows only once")
        name, rows = "examples", name
    name = str(name)
    if rows is None and name.endswith((".csv", ".jsonl")) and version is None:
        with open(name, encoding="utf-8-sig", newline="") as f:
            records = (
                csv.DictReader(f)
                if name.endswith(".csv")
                else (json.loads(line) for line in f if line.strip())
            )
            return dataset(Path(name).stem, records, input_key=input_key, expected_key=expected_key)
    if rows is None:
        if client is None:
            with Tracely() as connection:
                return dataset(name, version=version, client=connection)
        response = client.request(
            "GET",
            "/api/datasets/snapshot",
            params={"name": name, **({"version": version} if version is not None else {})},
        )
        return Dataset(name, canonical(response["rows"]), response["version"])
    if version is not None:
        raise ValueError("Only saved snapshots have version numbers")
    normalized = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or input_key not in row:
            raise ValueError(f"Row {i} needs an {input_key!r} field")
        item = dict(input=row[input_key], expected=row.get(expected_key))
        item.update(
            {
                k: row[k]
                for k in EXTRA.intersection(row)
                if k not in (input_key, expected_key) and row[k] is not None
            }
        )
        validate_example(item)
        normalized.append(item)
    if not normalized:
        raise ValueError("Provide at least one example")
    return Dataset(name, canonical(normalized))


def from_huggingface(
    repo, *, split="test", input_key="input", expected_key="expected", limit=None, **kwargs
):
    from itertools import islice

    try:
        from datasets import load_dataset
    except ImportError as exc:
        raise ImportError("Install datasets with pip install datasets") from exc
    rows = load_dataset(repo, split=split, **kwargs)
    return dataset(repo, islice(rows, limit), input_key=input_key, expected_key=expected_key)


def from_traces(name, references, *, client=None):
    """Pass a mapping from trace IDs to reviewed answers. Never train on a failed output."""
    if client is None:
        with Tracely() as connection:
            return from_traces(name, references, client=connection)
    rows = []
    for trace_id, expected in references.items():
        trace = client.request("GET", f"/api/traces/{segment(trace_id)}")
        inputs = [
            s["input"] for s in trace["spans"] if not s.get("parent_span_id") and s.get("input")
        ]
        if len(inputs) != 1:
            raise ValueError(f"Trace {trace_id} needs one root input")
        rows.append(dict(input=inputs[0], expected=expected))
    return dataset(name, rows)
