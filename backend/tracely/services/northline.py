"""A matched three-day Northline book of business. Only post events that have happened."""

import json
import random
from datetime import date, timedelta
from decimal import Decimal

from tracely.services.company import applications

PRODUCTS = [
    ("Linen napkins", 18),
    ("Oak serving tray", 48),
    ("Clay jug", 36),
    ("Ribbed tumbler", 14),
    ("Glazed bowl", 28),
    ("Pepper mill", 42),
    ("Cotton throw", 74),
    ("Indigo runner", 35),
    ("Oval platter", 39),
    ("Cork coasters", 16),
]
CONTACTS = [
    (
        "Address correction",
        "Could you change the flat number before dispatch?",
        "Updated the label and notified the packing desk.",
    ),
    (
        "Collection point",
        "Can the parcel be held for collection while I'm away?",
        "Parcel shop diversion confirmed.",
    ),
    (
        "Receipt copy",
        "Could you resend the card receipt for my expenses?",
        "Sent the PDF to the purchaser.",
    ),
    (
        "Split delivery",
        "Only part of the order arrived. Is a second box coming?",
        "Linked both consignments. The second arrived this morning.",
    ),
    (
        "Packaging",
        "Please avoid plastic wrap if possible.",
        "Added a paper wrap request for the warehouse.",
    ),
    (
        "Delivery photo",
        "Where did the driver leave the box?",
        "Neighbour confirmed receipt at number 28.",
    ),
]


def desktop_tabs(order: str) -> list[str]:
    """Open the same case across apps at the start of each shift."""
    return [
        "http://support.northline.internal:8765/",
        "http://mail.northline.internal:8767/",
        f"http://orders.northline.internal:8768/dashboard/orders/{order}/",
        f"http://accounts.northline.internal:8766/northline/journal/?filter={order}",
    ]


def suite(inbox, record, day):
    monday = date.fromisoformat(record["monday"])
    data = applications(inbox, record, day)
    current = inbox["current"]

    def case(name):
        return next(t for t in data[name]["tickets"] if t["id"] == current)

    ticket, dispatch, mail = case("account"), case("dispatch"), case("mail")
    rng = random.Random(f"store/{record['study']}/{record['rep']}")
    shift = ticket["updated"]
    order = ticket["order"]
    client = ticket["customer"]
    ledger = [
        'option "title" "Northline"',
        'option "operating_currency" "USD"',
        f"{monday - timedelta(days=365)} open Assets:Card USD",
        f"{monday - timedelta(days=365)} open Income:Sales USD",
        f"{monday - timedelta(days=365)} open Expenses:Returns USD",
        f"{monday - timedelta(days=365)} open Income:Delivery USD",
    ]

    def post(dt, number, name, description, amount, delivery=0):
        ledger.extend(
            [
                f'{dt} * "{name}" "{number} · {description} · USD {amount:+.2f}"',
                f"  Assets:Card  {amount:.2f} USD",
            ]
        )
        if delivery:
            ledger.append(f"  Income:Delivery  -{delivery:.2f} USD")
        ledger.append("  Income:Sales" if delivery else "  Expenses:Returns")

    orders = []
    archive = []
    letters = []

    def sale(dt, num, name, item, units, total, status, events, coupon=0):
        orders.append(
            dict(
                number=num,
                date=str(dt),
                name=name,
                sku=item.upper().replace(" ", "-"),
                item=item,
                units=units,
                total=total,
                status=status,
                events=events,
                coupon=coupon,
            )
        )
        post(dt, num, name, f"Card capture · {units} × {item} · delivery $8", total, 8)

    names = [
        f"{f} {surname}"
        for f in "Erin Daria Noel Leon Ola Jude Grace Maya Ben Suki Ali Josh Rosa Eli Minh Ana".split()
        for surname in "Kaur Tran Ortiz Liu Cook Diaz Ellis Brown".split()
    ]
    rng.shuffle(names)
    for i in range(144):
        name = names[i % len(names)]
        item, price = rng.choice(PRODUCTS)
        qty = rng.randint(1, 4)
        dt = monday - timedelta(days=rng.randint(8, 112))
        num = f"NL-{6300 + i}"
        ref = f"FP-{3401 + i}"
        delivery = dt + timedelta(days=rng.randint(2, 5))
        sale(
            dt,
            num,
            name,
            item,
            qty,
            price * qty + 8,
            "Delivered",
            [[f"{delivery}T13:40", "Delivered", ref, qty]],
        )
        if i % 7 == 0:
            post(delivery, num, name, "Courtesy credit", -rng.randint(2, 6))
        if i % 3 == 0:
            title, question, answer = rng.choice(CONTACTS)
            archive.append(
                dict(
                    pk=6200 + i,
                    customer=name,
                    title=f"{title} · {num}",
                    question=question,
                    reply=answer,
                    date=str(dt),
                    closed=i % 9 != 0,
                )
            )
        if i % 2 == 0:
            topic, sender, address, body = [
                (
                    "Proof of delivery",
                    "Finch Operations",
                    "collections@finch.example",
                    f"{qty} × {item} delivered to {name}. The signed receipt is available under {ref}.",
                ),
                (
                    "Packing slip",
                    "Dispatch",
                    "dispatch@northline.internal",
                    f"{num} left the warehouse with {qty} × {item}. Finch tracking reference {ref}.",
                ),
                (
                    "Delivery confirmation",
                    name,
                    name.lower().replace(" ", ".") + "@mail.example",
                    f"Hi Jamie, the {item.lower()} arrived safely. Thanks for checking in!",
                ),
                (
                    "Re: Delivery window",
                    "Finch South",
                    "south@finch.example",
                    f"Hi, the driver marked {ref} delivered this afternoon. Let us know if {name} still needs help.",
                ),
            ][(i // 2) % 4]
            letters.append(
                dict(
                    subject=f"{num} · {topic}",
                    sender=sender,
                    address=address,
                    date=str(dt if sender == "Dispatch" else delivery)
                    + f"T{13 + i % 5}:{i * 7 % 60:02d}",
                    body=body,
                )
            )
    for num, when, item, total in [
        ("NL-8031", monday - timedelta(days=10), "Cream mug", 42),
        ("NL-8108", monday - timedelta(days=0), "Serving bowl", 36),
        ("NL-7922", monday - timedelta(days=27), "Linen runner", 47.5),
        ("NL-7731", monday - timedelta(days=60), "Side plate", 48),
    ]:
        sale(
            when,
            num,
            client,
            item,
            2 if num == "NL-8031" else 4 if num == "NL-7731" else 1,
            total,
            "In transit" if num == "NL-8108" else "Delivered",
            [],
        )
    post(monday - timedelta(days=8), "NL-8031", client, "Courtesy credit", -5)
    events = []
    for (stamp, label, location), qty in zip(dispatch["scans"], [3, 3, 3, 2, 1, 3]):
        when = stamp.split(" · ")[0]
        offset = {"Jun 12": -3, "Jun 13": -2, "Jun 15": 0, "Mon": 0, "Tue": 1, "Wed": 2}[when]
        dt = (monday + timedelta(days=offset)).isoformat()
        events.append([dt + "T" + stamp[-5:], label, mail["thread"] + " · " + location, qty])
    sale(monday - timedelta(days=3), order, client, "Sage mug", 3, 68, "Delivered", events, 12)
    for stamp, num, description, amount in case("finance")["ledger"]:
        if num == order and "credit" in description.lower():
            dt = monday + timedelta(days=["Mon", "Tue", "Wed"].index(stamp[:3]))
            post(dt, num, client, description, Decimal(amount.replace("−", "-").replace("$", "")))
    subject = f"{mail['thread']} · {order} · Wet carton"
    # New mail each day, retaining the earlier message below it.
    body = (
        mail["mail"]
        + "\n\n"
        + mail["note"]
        + "\n\n"
        + mail["partner"]
        + "\nFinch Parcel · Regional collections"
    )
    for n, (stamp, text) in enumerate([["Mon 09:10", ""], *mail["updates"]]):
        if n:
            body = text + "\n\n— Earlier correspondence —\n" + body
        letters.append(
            dict(
                subject=("Re: " if n else "") + subject,
                sender=mail["partner"],
                date=str(monday + timedelta(days=n)) + "T" + stamp[-5:],
                body=body,
            )
        )
    return {
        "account.json": json.dumps(
            {**data["account"], "archive": archive, "monday": monday.isoformat()}
        ),
        "orders.json": json.dumps(dict(shift=shift, current=order, orders=orders)),
        "letters.json": json.dumps(letters, ensure_ascii=False),
        "northline.bean": "\n".join(ledger) + "\n",
    }
