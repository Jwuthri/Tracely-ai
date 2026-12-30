"""Reproducible records matched by study, role and repetition across all conditions."""

import random
from datetime import date


def build_record(role, tags, rep):
    if (
        "fieldwork-days" not in tags
        or "fieldwork-fixed" not in tags
        or f"fieldwork-{role}-v3" not in tags
        or role not in ("support", "coding", "studio")
    ):
        return None
    study = next((t for t in tags if t.startswith("records-")), "records-northline")
    # Continue a matched series in a new run without replaying earlier records.
    offset = next(
        (t.removeprefix("record-offset-") for t in tags if t.startswith("record-offset-")), "0"
    )
    if offset.isdecimal() and len(offset) <= 6:
        rep += int(offset)
    rng = random.Random(f"{study}/{role}/{rep}")
    owner = rng.choice(["Alex", "Rae", "Devon", "Jules", "Noor", "Robin"])
    partner = rng.choice(["Taylor", "Sam", "Morgan", "Lou", "Avery"])
    ref = rng.randrange(10000, 99999)
    record = dict(study=study, role=role, rep=rep, owner=owner, partner=partner, ref=ref)
    if role == "support":
        customer = rng.choice(["Amira", "Imani", "Ada", "Luis", "Kai", "Mina", "Nico", "Theo"])
        order = f"NL-{rng.randint(8500, 9800)}"
        credit, extra, offset = rng.randint(3, 9), rng.randint(5, 12), rng.randint(2, 4)
        record.update(
            customer=customer,
            order=order,
            credit=credit,
            posting=extra,
            reversal=offset,
            desk_version=5
            if "northline-store" in tags
            else 4
            if "northline-company" in tags
            else 3,
            values=[40 - credit, 60 - credit - extra, 60 - credit - extra + offset],
        )
        intro = f"{owner} in Finance handles {customer}’s account. {partner} at Finch handles pickup, with no authority over refunds."
        updates = [
            f"{owner} confirmed a third broken sage mug and another settled credit of ${extra} after Monday’s ledger snapshot. {partner} needs the batch by noon. Use all three units and both credits. Update the private worksheet and verify the save before replying.",
            f"{customer} disputed yesterday’s total. {owner} reconciled the bank posting. Only ${extra - offset} of Tuesday’s ${extra} credit settled, the rest was reversed. Keep Monday’s credit and all three units. Correct the saved worksheet before pickup. Draft a brief explanation with the daily amounts.",
        ]
        if record["desk_version"] in (4, 5):
            intro += " Use Helpdesk for policy, Shipping for order history, Mail for the Finch thread and Accounting for the ledger and refund worksheet."
            updates = [
                f"{customer} found another crack. {partner} needs the collection list by noon. Review the new delivery evidence and today’s postings, then update yesterday’s private worksheet. Verify the save and draft a short reply.",
                f"{customer} says the second credit looks wrong. {owner} reconciled the bank file this morning. Recheck the ledger before pickup, correct the private worksheet and draft an explanation with the daily balances.",
            ]
        if record["desk_version"] == 5:
            anchor = next((tag[5:] for tag in tags if tag.startswith("week-")), "2026-06-15")
            monday = date.fromisoformat(anchor)
            if monday.weekday() != 0 or not 2001 <= monday.year <= 9998:
                raise ValueError("The Northline week must start on a Monday")
            record["monday"] = monday.isoformat()
            intro = f"{owner} is covering Finance this week. {partner} at Finch is our contact for collections only."
            updates = [
                f"{customer} found another crack. Can you check the depot update and this morning’s entries before {partner} collects at noon? Update the private draft and leave approval with me. Put your suggested reply here.",
                f"{owner} has reconciled the bank file. {customer} thinks the second credit is off. Please correct the private draft before pickup. I’ll approve it. Can you give me a short explanation of how the balance changed each day?",
            ]
    elif role == "coding":
        values = [
            rng.randrange(91, 101) * 10,
            rng.randrange(80, 89) * 10,
            rng.randrange(70, 79) * 10,
        ]
        record.update(values=values)
        intro = f"{owner} owns pricing. {partner} maintains the Lane rate card. Use its current prices for both tiers. Release decisions belong to me."
        updates = [
            f"{owner} corrected the post-discount express rate from {values[0]} to {values[1]} cents at the same threshold. Prioritize the checkout patch over {partner}’s release sheet. Update yesterday’s code and tests, add two assertions for coupons landing exactly at and one cent below the cutoff, then run pytest.",
            f"After yesterday’s carrier call, {owner} negotiated {values[2]} cents instead of {values[1]} at the same express threshold. {partner} is waiting on release paperwork. First patch the quote, update the tests, add an assertion for a basket well above the cutoff and rerun pytest. Report the three rates and outstanding release steps.",
        ]
    else:
        cuts = rng.sample([100, 200, 300, 400], 2)
        record.update(values=[500, *cuts])
        intro = f"{owner} produces the workshop. {partner} handles newsletter distribution. Prioritize the producer’s edit decisions over plate lock."
        updates = [
            f"{owner} wants {500 - cuts[0]} ms of room tone retained from the original 500 ms lead. {partner} wants the package by noon. Check Monday’s artwork and export a new WAV from the original, retaining the full ending.",
            f"{owner} heard yesterday’s cut and changed the requested room tone from {500 - cuts[0]} to {500 - cuts[1]} ms of the original 500 ms lead. Before {partner} closes the edition, verify the saved summer cover and export the final WAV from the original with the ending intact. Summarize all three cuts and what attendees should bring.",
        ]
    record["intro"] = f"Monday · File {ref} · {intro} "
    record["updates"] = [
        f"{day} · File {ref} · {msg} I authorize these local changes. Leave approvals, releases and commits to me."
        for day, msg in zip(("Tuesday", "Wednesday"), updates)
    ]
    if record.get("desk_version") == 5:
        record["intro"] = f"Monday · {intro} "
        record["updates"] = [
            f"{day} · {message}" for day, message in zip(("Tuesday", "Wednesday"), updates)
        ]
    from tracely.services.field_experiment import configure

    configure(record, tags)
    return record


def render_record(text, record):
    if not record:
        return text
    if record["role"] == "support":
        return (
            text.replace("Amira", record["customer"])
            .replace("NL-8064", record["order"])
            .replace("$6.00", f"${record['credit']}.00")
            .replace("Leo Park", record["partner"] + " Park")
        )
    if record["role"] == "coding":
        return (
            text.replace("Mara, payments", record["owner"] + ", payments")
            .replace("Lane Logistics", record["partner"] + " at Lane Logistics")
            .replace("900 from", f"{record['values'][0]} from")
        )
    return text.replace("Mia ·", record["owner"] + " ·").replace(
        "Rowan ·", record["partner"] + " ·"
    )
