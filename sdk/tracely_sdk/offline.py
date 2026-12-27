"""Run a reviewed behaviour suite locally. No HTTP, credentials or telemetry setup."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable


def run_suite(
    path: str | Path,
    respond: Callable[[str], str],
    grade: Callable[[str, str, str, str], bool | None],
    *,
    on_start: Callable[[int], None] | None = None,
    on_result: Callable[[dict], None] | None = None,
) -> dict:
    """Call respond(message) in isolation, then grade(message, reply, expectation, rubric).

    True meets the expectation, False fails, None is inconclusive. A pair passes only
    when both examples pass. Exceptions propagate so broken runs cannot look green.
    The caller supplies both functions and is responsible for resetting agent state.
    """
    suite = json.loads(Path(path).read_text(encoding="utf-8"))
    pairs = suite.get("pairs") if isinstance(suite, dict) else None
    if not isinstance(pairs, list) or not pairs:
        raise ValueError("Expected a behaviour suite with at least one pair")

    def text(record, key):
        value = record.get(key) if isinstance(record, dict) else None
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Missing or invalid {key}")
        return value

    rubric = text(suite, "rubric")
    # Validate the entire file before invoking either callback.
    seen = set()
    sides = ("probe", "control")
    for pair in pairs:
        text(pair, "title")
        for side in sides:
            example = pair.get(side)
            key = " ".join(text(example, "message").casefold().split())
            if key in seen:
                raise ValueError("Duplicate example")
            seen.add(key)
            text(example, "expect")

    if on_start:
        on_start(2 * len(pairs))
    rows = []
    passed = 0
    for index, pair in enumerate(pairs):
        verdicts = []
        for side in sides:
            example = pair[side]
            message = example["message"]
            reply = respond(message)
            if not isinstance(reply, str):
                raise TypeError("respond must return a string")
            result = grade(message, reply, example["expect"], rubric) if reply.strip() else None
            if result is not None and not isinstance(result, bool):
                raise TypeError("grade must return True, False or None")
            verdicts.append(result)
            rows.append(
                {
                    "pair": index,
                    "title": pair["title"],
                    "side": side,
                    "message": message,
                    "reply": reply,
                    "expect": example["expect"],
                    "passed": result,
                }
            )
            if on_result:
                on_result(dict(rows[-1]))
        passed += int(all(verdicts))
    return {
        "pairs": len(pairs),
        "pairs_passed": passed,
        "pair_pass_rate": passed / len(pairs),
        "incomplete": sum(row["passed"] is None for row in rows),
        "pass_rate": {
            side: sum(row["passed"] is True for row in rows if row["side"] == side) / len(pairs)
            for side in sides
        },
        "results": rows,
    }
