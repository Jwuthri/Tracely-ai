"""Explain a change in one metric without assigning causation to a release."""

from collections import defaultdict

from tracely.infrastructure.spans.investigations import PERCENTILES


def compare(
    metric: str, rows: list[dict], agents: dict[str, str], versions: dict[tuple[str, str], str]
) -> dict:
    """Decompose additive totals and rates. Percentiles are only comparable within a cohort."""
    rate = metric in ("failures", "errors")
    latency = metric in PERCENTILES
    pairs = defaultdict(dict)
    for row in rows:
        key = row["dimension"], row["owner_id"], row["item"]
        pairs[key][bool(row["recent"])] = row

    totals = pairs.pop(("total", "", ""), {})
    sizes = [totals.get(recent, {}).get("n", 0) for recent in (False, True)]
    comparable = all(sizes)

    def point(pair, recent):
        row = pair.get(recent)
        if not row:
            return {"n": 0, "value": None if rate or latency else 0}
        n, amount = row["n"], row["amount"]
        return {"n": n, "value": amount * 100 / n if rate else amount}

    before, after = point(totals, False), point(totals, True)
    delta = after["value"] - before["value"] if comparable else None
    grouped = {"agent": [], "model": [], "version": []}

    for (dimension, owner, item), pair in pairs.items():
        name = agents.get(owner, "Unknown agent" if owner else "Unassigned")
        if dimension == "version":
            label = versions.get((owner, item), "Unknown version" if item else "No unique version")
            name += " · " + label
        if dimension == "model":
            name = item or "No model recorded"
        if dimension == "mixed":
            dimension, name = "model", "Multiple models"

        previous, current = point(pair, False), point(pair, True)
        effect = None
        if comparable:
            if rate:
                # Each group contributes its failures divided by ALL traces in its period.
                # Summing the differences recovers the overall change in percentage points,
                # even when the traffic mix changed or a group appeared/disappeared.
                effect = 100 * (
                    pair.get(True, {}).get("amount", 0) / sizes[1]
                    - pair.get(False, {}).get("amount", 0) / sizes[0]
                )
            elif not latency or (previous["n"] and current["n"]):
                effect = current["value"] - previous["value"]

        def example(recent):
            row = pair.get(recent)
            if row and (not rate or row["amount"] > 0):
                return row["example"]
            return None

        grouped[dimension].append({
            "name": name, "before": previous, "after": current, "effect": effect,
            "example": example(True), "prior_example": example(False),
        })

    def rank(row):
        effect = row["effect"]
        # Surface changes in the same direction first. When flat, show offsetting movements.
        direction = 1 if not delta or delta > 0 else -1
        movement = (effect * direction if delta else abs(effect)) if effect is not None else 0
        return (-movement, -(row["after"]["value"] or 0), -row["after"]["n"], row["name"])

    return {
        "before": before, "after": after, "delta": delta,
        "groups": {k: sorted(v, key=rank)[:8] for k, v in grouped.items()},
    }
