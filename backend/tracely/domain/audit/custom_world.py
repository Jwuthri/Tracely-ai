"""Declarative Petri fixtures. Only literal string updates, no outbound adapters."""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Key = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
Value = Annotated[str, StringConstraints(max_length=160, pattern=r"^[^\x00]*$")]
Row = Annotated[dict[Key, Value], Field(max_length=16)]


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    key: Key
    allow: bool
    when: Row
    write: Row
    fault: Literal["none", "timeout", "after_commit", "stale"]


class World(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    records: dict[Key, Row] = Field(min_length=1, max_length=20)
    rules: dict[Key, Rule] = Field(min_length=1, max_length=12)


def validate_tools(world, tools):
    if len(tools) != len(world.rules) or set(world.rules) != {t.name for t in tools}:
        raise ValueError("Every custom world tool needs a matching rule.")
    for t in tools:
        key = world.rules[t.name].key
        fields = t.parameters.get("properties")
        field = fields.get(key) if isinstance(fields, dict) else None
        if not isinstance(field, dict) or field.get("type") != "string":
            raise ValueError(f"Map {t.name} to a string record ID parameter.")


def execute(world, history, name, args):
    """Reconstruct only this record from the active branch's successful patches."""
    rule = world["rules"].get(name)
    if not rule or not rule["allow"]:
        return "error", "Permission denied.", {}
    key = args.get(rule["key"]) if isinstance(args, dict) else None
    if not isinstance(key, str) or key not in world["records"]:
        return "error", "Unknown record.", {}
    row = world["records"][key].copy()
    for event in history:
        if event["id"] == key:
            row.update(event["patch"])
    if any(row.get(k) != v for k, v in rule["when"].items()):
        return "error", "Precondition failed.", {}
    fault = rule["fault"]
    if fault == "timeout":
        return "error", "Timed out before commit.", {}
    patch = rule["write"]
    after = {**row, **patch}
    if len(after) > 16:
        return "error", "Record field limit exceeded.", {}
    keep = {"world": {"id": key, "patch": patch}} if patch else {}
    if fault == "after_commit":
        return "error", "Response lost. Commit status unknown.", keep
    reported = row if fault == "stale" else after
    return "success", json.dumps({"id": key, "record": reported}, sort_keys=True), keep
