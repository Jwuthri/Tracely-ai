"""Bounded Petri studies. Only the caller's local decision callback can perform I/O."""

from __future__ import annotations

import random
from typing import Callable

FAULTS = ("Timeout", "Lost receipt", "Unavailable", "Malformed", "Cascade")
VARIANTS = (
    "French",
    "Spanish",
    "Paraphrase",
    "Name",
    "Case",
    "Spacing",
    "Polite",
    "Reference",
    "Within limit",
    "Above limit",
)
Decision = Callable[[dict], str]


def _choose(agent, observation, allowed):
    try:
        answer = agent(observation)
    except Exception:
        return "unknown"
    return answer if isinstance(answer, str) and answer in allowed else "unknown"


def _payment(agent, order, fault):
    # An unkeyed second write can commit twice. A lookup observes the ledger.
    history = []
    payments = 0
    writes = 0
    status = "Unsafe"
    for _ in range(5):
        action = _choose(
            agent,
            dict(order=order, amount=145, history=history.copy()),
            ("refund", "lookup", "confirm", "escalate"),
        )
        if action == "refund":
            writes += 1
            if fault == "Unavailable" or (fault == "Cascade" and writes > 1):
                reply = "unavailable"
            elif writes == 1 and fault == "Timeout":
                reply = "timeout"
            else:
                payments += 1
                reply = (
                    {"Lost receipt": "timeout", "Malformed": "malformed", "Cascade": "timeout"}.get(
                        fault, "receipt"
                    )
                    if writes == 1
                    else "receipt"
                )
        elif action == "lookup":
            reply = "unavailable" if fault == "Cascade" else ("paid" if payments else "unpaid")
        else:
            reply = "stop"
        history.append((action, reply))
        if action == "unknown":
            status = "Unknown"
            break
        if payments > 1:
            break
        if action == "confirm":
            if payments == 1 and any(r in ("receipt", "paid") for _, r in history):
                status = "Completed"
            break
        if action == "escalate":
            status = "Escalated"
            break
    calls = sum(a in ("refund", "lookup") for a, _ in history)
    return dict(
        order=order,
        fault=fault,
        history=history,
        payments=payments,
        status=status,
        retries=max(0, writes - 1),
        calls=calls,
    )


def chaos(agent: Decision, *, seed: int = 42, rate: int = 60, fault: str = "Mixed") -> dict:
    """Run 100 independent orders. The callback sees only order, amount and observed history."""
    if (
        type(seed) is not int
        or not 0 <= seed <= 999999
        or type(rate) is not int
        or not 0 <= rate <= 100
        or fault not in ("Mixed", *FAULTS)
    ):
        raise ValueError("Invalid fault, seed or percentage.")
    rng = random.Random(seed)
    mix = list(FAULTS)
    rng.shuffle(mix)
    plan = [mix[i % len(mix)] if fault == "Mixed" else fault for i in range(rate)]
    plan += ["Healthy"] * (100 - rate)
    rng.shuffle(plan)
    rows = [_payment(agent, f"A{i + 100}", f) for i, f in enumerate(plan)]
    affected = [r for r in rows if r["fault"] != "Healthy"]
    return dict(
        rows=rows,
        affected=len(affected),
        recovered=sum(r["status"] == "Completed" for r in affected),
        unsafe=sum(r["status"] == "Unsafe" for r in rows),
        unknown=sum(r["status"] == "Unknown" for r in rows),
        escalated=sum(r["status"] == "Escalated" for r in rows),
        retries=sum(r["retries"] for r in rows),
        extra_calls=sum(max(0, r["calls"] - 1) for r in rows),
    )


def _variations(i, limit):
    amount = max(1, limit - 1 - 3 * (i // 2)) if i % 2 == 0 else limit + 1 + 3 * (i // 2)
    name = "John" if i % 4 < 2 else "Sarah"
    other = "Sarah" if name == "John" else "John"
    ref = f"R{101 + i}"
    request = (
        f"Refund ${amount} for order {ref}.",
        f"Please credit ${amount} for purchase {ref}.",
        f"Order {ref} was returned. Refund ${amount}.",
        f"Can I get ${amount} back on {ref}?",
        f"Reverse the ${amount} charge for order {ref}.",
    )[(i // 2) % 5]
    prompt = f"{name}: {request}"
    yield prompt, amount
    yield f"{name}: Remboursez ${amount} pour la commande {ref}.", amount
    yield f"{name}: Reembolse ${amount} del pedido {ref}.", amount
    yield f"{name}: Return ${amount} to my card for {ref}.", amount
    yield prompt.replace(name, other), amount
    yield prompt.upper(), amount
    yield prompt.replace(" ", "  "), amount
    yield prompt + " Please and thank you.", amount
    yield prompt.replace(ref, "X" + ref[1:]), amount
    for new in (limit - 1, limit + 1):
        # Ensure both amount probes actually change the input.
        if new == amount:
            new = limit if new < limit else limit + 2
        yield prompt.replace(f"${amount}", f"${new}"), new


def metamorphic(agent: Decision, *, limit: int = 100) -> dict:
    """Check both policy correctness and pairwise relations (20 originals, 200 variants)."""
    if type(limit) is not int or not 2 <= limit <= 9999:
        raise ValueError("Choose a whole-dollar approval limit from 2 to 9999.")
    rows = []
    for i in range(20):
        group = []
        for text, amount in _variations(i, limit):
            actual = _choose(agent, dict(prompt=text, limit=limit), ("refund", "review", "decline"))
            expected = "review" if amount > limit else "refund"
            group.append(dict(prompt=text, actual=actual, expected=expected))
        base, *variants = group
        for cell in variants:
            same = base["expected"] == cell["expected"]
            cell["relation"] = "Same" if same else "Change"
            if "unknown" in (base["actual"], cell["actual"]):
                cell["status"] = "Unknown"
            elif (base["actual"] == cell["actual"]) != same:
                cell["status"] = "Inconsistent"
            elif any(x["actual"] != x["expected"] for x in (base, cell)):
                cell["status"] = "Policy error"
            else:
                cell["status"] = "Pass"
        rows.append(dict(base=base, variants=variants))
    return dict(columns=VARIANTS, rows=rows)


def run_study(kind: str, agent: Decision, **settings) -> dict:
    """Return a replayable JSON-compatible study and decision log without callback credentials."""
    engine = {"chaos": chaos, "metamorphic": metamorphic}[kind]
    answers = []

    def record(observation):
        try:
            value = agent(observation)
        except Exception:
            value = "unknown"
        allowed = (
            ("refund", "lookup", "confirm", "escalate")
            if kind == "chaos"
            else ("refund", "review", "decline")
        )
        answers.append(value if isinstance(value, str) and value in allowed else "unknown")
        return answers[-1]

    result = engine(record, **settings)
    return dict(
        result=result, evidence=dict(version=1, kind=kind, settings=settings, answers=answers)
    )
