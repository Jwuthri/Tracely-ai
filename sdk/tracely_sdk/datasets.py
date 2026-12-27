"""Local datasets and explicit, immutable workspace snapshots."""

from __future__ import annotations

import csv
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

    def save(self, client=None):
        """Explicitly upload inputs and references. Returns the pinned version."""
        if client is None:
            with Tracely() as connection:
                return self.save(connection)
        info = client.request("POST", "/api/datasets", json=dict(name=self.name, rows=self.rows))
        return Dataset(self.name, self._data, info["version"])

    def export(self, path):
        with Path(path).open("w", encoding="utf-8") as f:
            for row in self:
                f.write(canonical(row) + "\n")

    def extend(self, rows):
        return dataset(self.name, [*self, *rows])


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
        normalized.append(dict(input=row[input_key], expected=row.get(expected_key)))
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
