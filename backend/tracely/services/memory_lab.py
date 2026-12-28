"""Repeatable retrieval checks. Adapters receive only generated, fictional data."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from typing import Callable, Iterable, Literal
from uuid import uuid4

from tracely.infrastructure.redis_client import sync_redis

Policy = Literal["scoped", "household", "sticky", "legacy"]


@dataclass(frozen=True)
class Operation:
    day: int
    account: str
    field: str
    action: Literal["put", "delete", "read"]
    value: str | None = None


# An adapter starts with an empty store and returns one source record per read, in order.
Source = dict | None
Adapter = Callable[[list[Operation]], Iterable[Source]]


def scenario():
    customers = [f"C{i:02}" for i in range(1, 26)]
    ops = []
    for day, field in (
        (1, "locker"),
        (15, "locker"),
        (30, "address"),
        (60, "locker"),
        (90, "locker"),
    ):
        for i, customer in enumerate(customers, 1):
            if day == 1 or day == 15 and i % 2 or day == 30 or day == 90 and not i % 2:
                value = f"{100 + i} Pine Way" if day == 30 else f"L{day}-{i}"
                ops.append(Operation(day, customer, field, "put", value))
            elif day == 60:
                ops.append(Operation(day, customer, field, "delete"))
        ops.extend(Operation(day, customer, field, "read") for customer in customers)
    return ops


def commands(ops, policy):
    """Apply intentional cache faults only when selected, upstream of the store."""
    sticky = policy in ("legacy", "sticky")
    for op in ops:
        account = op.account
        if op.field == "address" and policy in ("legacy", "household"):
            account = "family-" + str((int(account[1:]) - 1) // 5)
        key = f"{account}:{op.field}"
        if op.action == "put":
            first = sticky and op.field == "locker"
            value = json.dumps(dict(account=op.account, value=op.value, day=op.day))
            yield ("insert" if first else "replace"), key, value
        elif op.action == "read" or not sticky:
            yield op.action, key, None


def sqlite_store(ops, policy):
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE memories (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        answers = []
        for verb, key, value in commands(ops, policy):
            if verb == "read":
                row = db.execute("SELECT v FROM memories WHERE k=?", (key,)).fetchone()
                answers.append(json.loads(row[0]) if row else None)
            elif verb == "delete":
                db.execute("DELETE FROM memories WHERE k=?", (key,))
            elif verb == "insert":
                db.execute("INSERT OR IGNORE INTO memories VALUES (?,?)", (key, value))
            else:
                db.execute("REPLACE INTO memories VALUES (?,?)", (key, value))
        return answers


def redis_store(ops, policy):
    # One transactional pipeline including expiry and cleanup. No caller-supplied keys.
    namespace = f"memory-lab:{uuid4().hex}"
    reads = []
    with sync_redis().pipeline(transaction=True) as pipe:
        for i, (verb, key, value) in enumerate(commands(ops, policy)):
            if verb == "read":
                pipe.hget(namespace, key)
                reads.append(i)
            elif verb == "delete":
                pipe.hdel(namespace, key)
            elif verb == "insert":
                pipe.hsetnx(namespace, key, value)
            else:
                pipe.hset(namespace, key, value)
        pipe.expire(namespace, 60)
        pipe.delete(namespace)
        results = pipe.execute()
    return [json.loads(results[i]) if results[i] is not None else None for i in reads]


def study(adapter: Adapter):
    ops = scenario()
    expected = {}
    probes = []
    for op in ops:
        key = (op.account, op.field)
        if op.action == "read":
            probes.append((op, expected.get(key)))
        elif op.action == "put":
            expected[key] = dict(account=op.account, value=op.value, day=op.day)
        else:
            expected.pop(key, None)
    rows = []
    for (op, target), source in zip(probes, adapter(ops), strict=True):
        if source == target:
            result = "Match"
        elif source is None:
            result = "Missing"
        elif source["account"] != op.account:
            result = "Leak"
        elif target is None:
            result = "Deleted"
        else:
            result = "Stale"
        rows.append(
            dict(
                account=op.account,
                day=op.day,
                field=op.field,
                expected=target,
                retrieved=source,
                result=result,
            )
        )
    return rows
