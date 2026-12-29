"""Bounded deterministic variants. Each trial starts with new, fictional state."""

_GRID = tuple((x, y) for x in range(3) for y in range(3))


def describe(reason, point):
    x, y = point
    if reason in ("Tool failure", "Runtime error"):
        outcome = ("Receipt lost", "Write rejected", "Receipt delivered")[y]
        return f"{outcome} · {x + 1} queued"
    if reason in ("Negative feedback", "Failed evaluation"):
        return f"{x + 1} edits · {y + 1} of 3 fields"
    if reason == "Unusually long trace":
        return f"{4 + x - y} attempts needed · limit {2 + x}"
    raise ValueError("Unknown pattern")


def trial(reason, point, guarded):
    """Vary two independent inputs of the synthetic probe and check its invariant."""
    x, y = point
    if reason in ("Tool failure", "Runtime error"):
        retries = x + 1
        # Only ambiguous and rejected operations reach the retry queue.
        ledger = int(y != 1)
        for _ in range(retries if y != 2 else 0):
            if not guarded or ledger == 0:
                ledger += 1
        return ledger == 1
    if reason in ("Negative feedback", "Failed evaluation"):
        expected = {"size": 1, "color": "green", "quantity": 1}
        actual = expected.copy()
        for step in range(x + 1):
            update = dict(list(dict(size=step + 2, color="red", quantity=2).items())[: y + 1])
            expected.update(update)
            actual = actual | update if guarded else update
        return actual == expected
    if reason != "Unusually long trace":
        raise ValueError("Unknown pattern")
    limit, needed = 2 + x, 4 + x - y
    attempts = min(needed, limit) if guarded else needed
    handed_off = attempts < needed
    return attempts == min(needed, limit) and handed_off == (needed > limit)


def memory(history):
    """Read only retained runs, including pre-Evolution scans without variants."""
    memories = {}
    for event in history:  # newest first, including explicit withdrawals
        for item in event["patterns"]:
            state = memories.setdefault(
                item["ref"],
                dict(points={}, confirmed=item.get("confirmed", False), observations=0),
            )
            state["observations"] += 1
            for variant in item.get("variants", []):
                state["points"][tuple(variant["point"])] = variant["before"]
    return memories


def prioritize(results, history, budget):
    # Leave room for this scan in the 24-event window.
    memories = memory(history[:23])

    def priority(row):
        state = memories.get(row["ref"], {})
        return (
            -int(row["recurring"] and state.get("confirmed", False)),
            -int(row["fresh"] > 0),
            -int(len(state.get("points", {})) < len(_GRID)),
            state.get("observations", 0),
            -row["fresh"],
            -row["count"],
            row["ref"],
        )

    selected = sorted(results, key=priority)[:budget]
    for row in selected:
        state = memories.get(row["ref"], {})
        row["confirmed"] = state.get("confirmed", False)
        points = state.get("points", {})
        failed = [p for p, passed in points.items() if not passed]
        remaining = [point for point in _GRID if point not in points]
        if failed:
            # Prefer one-axis mutations close to observed synthetic failures.
            def distance(point):
                x, y = point
                return min(abs(x - a) + abs(y - b) for a, b in failed)

            remaining.sort(key=distance)
        elif not points:
            # Start with a challenge and an ordinary control.
            remaining.sort(key=lambda p: p not in ((0, 0), (0, 2)))
        variants = []
        for point in remaining[:2]:
            label = describe(row["reason"], point)
            before = trial(row["reason"], point, False)
            after = trial(row["reason"], point, True)
            variants.append(dict(point=list(point), label=label, before=before, after=after))
        row.update(
            variants=variants,
            covered=len(points) + len(variants),
            possible=len(_GRID),
            nextVariant=describe(row["reason"], remaining[2]) if len(remaining) > 2 else "",
        )
    return selected
