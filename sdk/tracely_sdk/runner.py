"""Bounded target execution and optional private, local result checkpoints."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .comparison import canonical


@dataclass
class Response:
    output: Any
    cost_usd: float | None = None
    messages: list[dict] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)

    def __post_init__(self):
        if self.cost_usd is not None and (not math.isfinite(self.cost_usd) or self.cost_usd < 0):
            raise ValueError("cost_usd must be finite and nonnegative")
        for events in (self.messages, self.tool_calls):
            if not isinstance(events, list) or not all(isinstance(item, dict) for item in events):
                raise ValueError("Messages and tool calls must be lists of dictionaries")


def chat_model(client, model, **options):
    """Use an existing chat completions client for generation and summaries."""

    def complete(prompt):
        result = client.chat.completions.create(
            model=model, messages=[{"role": "user", "content": prompt}], **options
        )
        text = result.choices[0].message.content
        if not isinstance(text, str):
            raise ValueError("The model did not return text")
        return text

    complete.__name__ = model
    complete._tracely_model = (model, options)
    return complete


def builtin(name, limit, forbidden):
    def check(values):
        value = values["output"]
        if name == "correctness":
            return value == values["expected"] if values["expected"] is not None else None
        if name == "nonempty":
            return value is not None and bool(str(value).strip())
        if name == "safety":
            text = str(value).casefold()
            return not (
                any(term.casefold() in text for term in forbidden)
                or re.search(
                    r"-----begin [\w ]*private key-----|\b(?:sk-|ghp_)[a-z0-9_-]{20,}", text
                )
            )
        if name == "cost":
            return None if values["cost_usd"] is None else values["cost_usd"] <= limit
        raise ValueError(f"Unknown evaluator {name!r}")

    if name not in ("cost", "correctness", "nonempty", "safety"):
        raise ValueError(f"Unknown evaluator {name!r}")
    return check, [
        "builtin-v1",
        name,
        limit if name == "cost" else None,
        forbidden if name == "safety" else None,
    ]


@contextmanager
def cache(path, signature):
    if path is None:
        yield None
        return
    file = Path(path)
    if not file.exists():
        os.close(os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    db = sqlite3.connect(file)
    try:
        db.execute(
            "CREATE TABLE IF NOT EXISTS progress (id INTEGER PRIMARY KEY, result TEXT NOT NULL)"
        )
        db.execute("INSERT OR IGNORE INTO progress VALUES(-1,?)", (signature,))
        db.commit()
        if db.execute("SELECT result FROM progress WHERE id=-1").fetchone()[0] != signature:
            raise ValueError(
                "Checkpoint has different data, targets or evaluators. Use a new checkpoint."
            )
        yield db
    finally:
        db.close()


def execute(tasks, evaluate, concurrency, db):
    """Only the caller thread owns the database and uploads ordered results."""
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        active = deque()

        def next_result():
            index, key, job, cached = active.popleft()
            if cached:
                return key, json.loads(cached[0])
            result = job.result()
            if db is not None:
                db.execute("INSERT INTO progress VALUES(?,?)", (index, canonical(result)))
                db.commit()
            return key, result

        try:
            for index, (key, position, row) in enumerate(tasks):
                cached = (
                    db.execute("SELECT result FROM progress WHERE id=?", (index,)).fetchone()
                    if db is not None
                    else None
                )
                job = (
                    None
                    if cached
                    else pool.submit(copy_context().run, evaluate, key, position, row)
                )
                active.append((index, key, job, cached))
                if len(active) == concurrency:
                    yield next_result()
            while active:
                yield next_result()
        finally:
            for _, _, job, _ in active:
                if job:
                    job.cancel()
            if db is not None:
                # Keep successes that finished out of order when an earlier job failed.
                for index, _, job, _ in active:
                    if job and not job.cancelled() and job.exception() is None:
                        db.execute(
                            "INSERT OR IGNORE INTO progress VALUES(?,?)",
                            (index, canonical(job.result())),
                        )
                db.commit()


def invoke(call, retries):
    start = time.perf_counter()
    for attempt in range(retries + 1):
        try:
            result = call()
            break
        except Exception:
            if attempt == retries:
                raise
            time.sleep(min(0.1 * 2**attempt, 2))
    return result, (time.perf_counter() - start) * 1000, attempt + 1
