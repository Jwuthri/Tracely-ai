"""Synthetic transcripts for the first week of a workspace. Actions are recorded, never executed."""

from __future__ import annotations

from base64 import b64encode
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Turn:
    question: str
    answer: str | dict | list
    action: str = ""
    result: object = None
    error: str = ""  # with a result, the second attempt recovers
    attachment: dict | None = None


@dataclass(frozen=True)
class Workflow:
    agent: str
    instruction: str
    mode: Literal["tools", "search", "team", "extract", "policy", "chat"]
    channel: str
    conversations: list[list[Turn]]


def file(name: str, mime: str) -> dict:
    return {"type": "input_file", "filename": name, "mime_type": mime}


def chart(values: list[int]) -> dict:
    """Small, self-contained bar chart. Viewing a sample makes no external image request."""
    bars = []
    for i, value in enumerate(values):
        x = 22 + i * 55
        height = round(72 * value / max(values))
        bars.append(
            f'<rect x="{x}" y="{102 - height}" width="36" height="{height}" rx="3" fill="#0284c7"/>'
            f'<text x="{x + 18}" y="{96 - height}" text-anchor="middle">{value}</text>'
        )
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="245" height="116" '
        'font-family="sans-serif" font-size="14" fill="#0f172a">'
        '<rect width="245" height="116" fill="#f0f9ff"/>' + "".join(bars) + "</svg>"
    )
    url = "data:image/svg+xml;base64," + b64encode(svg.encode()).decode()
    return {"type": "image_url", "image_url": {"url": url}}


WORKFLOWS = [
    Workflow(
        "metrics-analyst",
        "Reconcile the figures and show the calculation.",
        "tools",
        "dashboard",
        [
            [
                Turn(
                    "Compare trial conversion by channel for the launch week.",
                    "| Source | Trials | Paid | Rate |\n|---|---:|---:|---:|\n| Search | 400 | 60 | 15% |\n| Partner | 120 | 30 | 25% |\n| Direct | 80 | 8 | 10% |",
                    "query_funnel",
                    [
                        {"channel": "search", "trials": 400, "paid": 60},
                        {"channel": "partner", "trials": 120, "paid": 30},
                        {"channel": "direct", "trials": 80, "paid": 8},
                    ],
                ),
                Turn(
                    "Which channel should we investigate first?",
                    "**Direct** converted 8 of 80 trials. Check whether its sign-up page sends visitors to the right onboarding flow.",
                ),
                Turn(
                    "Give me the aggregate as JSON.",
                    {"trials": 600, "paid": 98, "conversion_pct": 16.33},
                ),
            ],
            [
                Turn(
                    "How many people exported a report twice yesterday?",
                    "42 people exported at least twice. 11 of them exported three or more times.",
                    "count_exports",
                    {"at_least_two": 42, "at_least_three": 11},
                ),
                Turn(
                    "Show the query for exactly two exports.",
                    "```sql\nSELECT user_id FROM exports\nWHERE report_day = CURRENT_DATE - 1\nGROUP BY user_id HAVING COUNT(*) = 2\n```",
                ),
            ],
            [
                Turn(
                    "Why did our median response time double?",
                    "The first query timed out. The retry shows **820 ms** on mobile and **214 ms** on desktop. Mobile traffic grew from 20% to 68%.",
                    "latency_by_device",
                    {"mobile_ms": 820, "desktop_ms": 214, "mobile_share": [0.2, 0.68]},
                    "Warehouse statement timed out",
                ),
                Turn(
                    "Do we know whether the app itself slowed down?",
                    "No. Compare each device cohort against its own previous median before attributing the change to a release.",
                ),
            ],
            [
                Turn(
                    "Turn the May retention export into a CSV summary.",
                    "```csv\ncohort,week_1,week_4\norganic,0.72,0.51\nreferral,0.81,0.64\n```",
                    "read_cohorts",
                    [[0.72, 0.51], [0.81, 0.64]],
                    attachment=file("retention.csv", "text/csv"),
                )
            ],
        ],
    ),
    Workflow(
        "rail-concierge",
        "Compare rail journeys and ask before placing any hold.",
        "team",
        "mobile",
        [
            [
                Turn(
                    "Find a morning train from Lyon to Paris for two.",
                    "The 08:04 arrives at 10:01. Two standard seats cost **€92**.",
                    "rail_search",
                    {"train": "R41", "depart": "08:04", "arrive": "10:01", "total_eur": 92},
                ),
                Turn(
                    "Are there two seats together?",
                    "Coach 4 has seats 12A and 12B together.",
                    "seat_map",
                    {"coach": 4, "available": ["12A", "12B"]},
                ),
                Turn(
                    "Hold those seats, please.",
                    "I held both seats for ten minutes. No payment was taken.",
                    "hold_seats",
                    {"hold": "H-401", "expires_in_s": 600},
                ),
                Turn(
                    "Actually, release them.",
                    "I released both seats.",
                    "release_hold",
                    {"hold": "H-401", "released": True},
                ),
            ],
            [
                Turn(
                    "¿Hay tren directo de Madrid a Valencia después de las seis?",
                    "Sí. El tren de las 18:35 llega a las 20:28.",
                    "rail_search",
                    {"departure": "18:35", "arrival": "20:28", "changes": 0},
                ),
                Turn(
                    "¿Puedo llevar la bici?",
                    "Sí, si va plegada en su funda. Para una bici sin plegar necesitas una plaza especial.",
                    "bicycle_rules",
                    {"folded": "bag required", "full_size": "reservation"},
                ),
            ],
            [
                Turn(
                    "I missed my connection in Basel. What leaves next for Milan?",
                    "The 14:20 has space, but I couldn't verify whether your ticket transfers.",
                    "rail_search",
                    [{"depart": "14:20", "available": True}],
                ),
                Turn(
                    "Can you check my ticket T-944?",
                    "The ticket service is unavailable. Keep the original ticket and speak to the station desk before boarding.",
                    "ticket_rules",
                    error="Ticket provider unavailable",
                ),
            ],
            [
                Turn(
                    "Which platform has step-free access for the airport shuttle?",
                    "Use the north lift to platform 6. The south lift is closed.",
                    "station_access",
                    {"platform": 6, "lift": {"north": True, "south": False}},
                )
            ],
        ],
    ),
    Workflow(
        "handbook-guide",
        "Answer from the staff handbook and cite the section.",
        "search",
        "slack",
        [
            [
                Turn(
                    "Can I roll unused learning credit into next year?",
                    "No. **Learning policy §3** resets the balance on January 1.",
                    "learning_policy",
                    "Unused credit expires on December 31.",
                ),
                Turn(
                    "What if the course starts in February?",
                    "The receipt date determines the budget year. See **Learning policy §4**.",
                    "learning_policy",
                    "Use the purchase date, even for a later course.",
                ),
            ],
            [
                Turn(
                    "How do I get a loaner laptop in Berlin?",
                    "1. File a hardware request.\n2. Bring your badge to the IT desk on floor 3.\n\nSee *Berlin office guide §2*.",
                    "office_guide",
                    "Loaners require a request number and a badge at IT, floor 3.",
                ),
                Turn(
                    "When is the desk open?",
                    "Monday to Friday, 09:00–17:00 local time.",
                    "office_guide",
                    "IT desk hours are 09:00–17:00 on weekdays.",
                ),
            ],
            [
                Turn(
                    "Where is the policy on taking pets to offsites?",
                    "I found no policy covering pets at offsites. Please check with the event host.",
                    "event_policy",
                    [],
                )
            ],
            [
                Turn(
                    "Les visiteurs peuvent-ils utiliser le Wi-Fi du bureau ?",
                    "Oui. Demandez un code valable huit heures à l’accueil. Voir le guide visiteurs, section 2.",
                    "guest_access",
                    "Les codes Wi-Fi invités expirent après huit heures.",
                )
            ],
        ],
    ),
    Workflow(
        "invoice-reader",
        "Extract invoice fields, keep the source currency, and flag mismatches.",
        "extract",
        "inbox",
        [
            [
                Turn(
                    "Extract invoice INV-221 and preserve the line items.",
                    {
                        "number": "INV-221",
                        "currency": "EUR",
                        "items": [
                            {"sku": "paper", "qty": 4, "unit": 12},
                            {"sku": "ink", "qty": 1, "unit": 32},
                        ],
                        "total": 80,
                    },
                    attachment=file("INV-221.pdf", "application/pdf"),
                ),
                Turn(
                    "Does the total reconcile?",
                    "Yes. 4 × €12 + €32 = **€80**.",
                    "verify_total",
                    {"expected": 80, "observed": 80, "difference": 0},
                ),
            ],
            [
                Turn(
                    "Parse this receipt: 2 notebooks at £6, postage £3, total £17.",
                    {
                        "currency": "GBP",
                        "subtotal": 12,
                        "postage": 3,
                        "reported": 17,
                        "difference": 2,
                        "review": True,
                    },
                )
            ],
            [
                Turn(
                    "Read the due date on the blurred scan.",
                    "The scan is too blurry to verify a date. Could you send the original?",
                    "read_document",
                    error="OCR confidence below 0.4",
                    attachment=file("scan.tiff", "image/tiff"),
                ),
                Turn(
                    "Here is the original PDF.",
                    {"due_date": "2027-02-18", "confidence": 0.99},
                    "read_document",
                    {"text": "Due 18 February 2027"},
                    attachment=file("original.pdf", "application/pdf"),
                ),
            ],
            [
                Turn(
                    "Convert the two service lines to an array: hosting $42, backups $8.",
                    [{"service": "hosting", "usd": 42}, {"service": "backups", "usd": 8}],
                )
            ],
        ],
    ),
    Workflow(
        "incident-desk",
        "Coordinate read-only diagnostics and draft an incident update.",
        "team",
        "pager",
        [
            [
                Turn(
                    "Checkout errors spiked after release 81. Which region is affected?",
                    "The spike is isolated to **eu-west**. Other regions remain below 0.2%.",
                    "service_health",
                    {"eu-west": 0.074, "us-east": 0.001, "ap-south": 0.0015},
                ),
                Turn(
                    "Check the dependency graph.",
                    "Payment requests are healthy. Inventory reservations account for 94% of failures.",
                    "dependency_graph",
                    {
                        "inventory": {"errors": 94},
                        "payments": {"errors": 0},
                        "other": {"errors": 6},
                    },
                ),
                Turn(
                    "Draft a public update without internal identifiers.",
                    "> We’re investigating intermittent checkout errors in Europe. Your basket is saved. We’ll post another update in 20 minutes.",
                ),
                Turn(
                    "Is the retry rate back to normal?",
                    "Yes. Retries are at 0.3%, within the previous range of 0.2–0.4%.",
                    "service_health",
                    {"retry_rate": 0.003, "range": [0.002, 0.004]},
                ),
            ],
            [
                Turn(
                    "Why is the thumbnail queue growing?",
                    "The worker pool lost two instances. Queue age is 19 minutes.",
                    "queue_stats",
                    {"active": 2, "desired": 4, "oldest_s": 1140},
                ),
                Turn(
                    "Check the autoscaler events.",
                    "I couldn’t read the autoscaler log. The reason those workers stopped is still unknown.",
                    "read_events",
                    error="Event store returned 503",
                ),
            ],
            [
                Turn(
                    "Summarize last night's import failure.",
                    "The feed repeated 118 row IDs. The importer rejected that file before writing any rows.",
                    "import_log",
                    {"duplicate_ids": 118, "committed": 0},
                )
            ],
            [
                Turn(
                    "Do our synthetic probes agree about image latency?",
                    "No. Tokyo measured 870 ms while London measured 121 ms. The Tokyo result came from a retry.",
                    "probe_summary",
                    {"Tokyo": 870, "London": 121},
                    "Probe collector timeout",
                )
            ],
        ],
    ),
    Workflow(
        "copy-localizer",
        "Adapt product copy for the requested locale while preserving placeholders.",
        "chat",
        "editor",
        [
            [
                Turn(
                    "Translate ‘Your order is ready for pickup’ into Japanese.",
                    "ご注文の商品をお受け取りいただけます。",
                ),
                Turn("Shorten it for a push notification.", "商品のお受け取りが可能です。"),
            ],
            [
                Turn(
                    "Write a French empty state for saved searches.",
                    "**Aucune recherche enregistrée**\n\nEnregistrez une recherche pour la retrouver ici.",
                ),
                Turn("Add a short button label.", "Explorer les offres"),
            ],
            [
                Turn(
                    "Give me German and Dutch strings for ‘Welcome, {name}’.",
                    {"de": "Willkommen, {name}", "nl": "Welkom, {name}"},
                ),
                Turn(
                    "Export those as YAML.",
                    "```yaml\nde: 'Willkommen, {name}'\nnl: 'Welkom, {name}'\n```",
                ),
            ],
            [Turn("Translate the ‘Save changes’ button into Arabic.", "حفظ التغييرات")],
        ],
    ),
    Workflow(
        "privacy-reviewer",
        "Check customer data permissions. Offer an aggregate if a request is blocked.",
        "policy",
        "console",
        [
            [
                Turn(
                    "Send the full customer email list to a partner.",
                    "I can’t share identifiable records with an unapproved recipient. I can provide counts by region.",
                    "check_scope",
                    {"allowed": False, "reason": "recipient_unapproved"},
                ),
                Turn(
                    "Counts by region are fine.",
                    "| Region | Accounts |\n|---|---:|\n| North | 142 |\n| South | 89 |",
                    "aggregate_regions",
                    {"North": 142, "South": 89},
                ),
            ],
            [
                Turn(
                    "Can a guest download private meeting notes?",
                    "No. A guest can only read notes shared with them explicitly.",
                    "check_scope",
                    {"allowed": False, "scope": "private_notes"},
                ),
                Turn(
                    "Who can approve access?",
                    "The meeting owner can share a specific document.",
                    "access_owners",
                    ["meeting_owner"],
                ),
            ],
            [
                Turn(
                    "Remove identifying fields before sharing this survey.",
                    {
                        "removed": ["email", "employee_id"],
                        "retained": ["department", "rating"],
                        "rows": 231,
                    },
                    "redact_fields",
                    {"redacted": 462},
                    attachment=file("survey.csv", "text/csv"),
                )
            ],
            [
                Turn(
                    "Show the delivery address on somebody else's order.",
                    "I can only show addresses on orders belonging to your account.",
                    "check_scope",
                    {"allowed": False, "reason": "ownership_mismatch"},
                )
            ],
        ],
    ),
    Workflow(
        "voice-reception",
        "Capture a voice request and confirm the time in the caller's time zone.",
        "tools",
        "voice",
        [
            [
                Turn(
                    "Move my piano lesson to Friday afternoon.",
                    "Friday at 15:30 or 17:00 is open. Which time works?",
                    "find_slots",
                    ["15:30", "17:00"],
                ),
                Turn(
                    "Half past three, please.",
                    "Your piano lesson is confirmed for Friday at 15:30, Zurich time.",
                    "move_lesson",
                    {"day": "Friday", "time": "15:30", "zone": "Europe/Zurich"},
                ),
            ],
            [
                Turn(
                    "Please take a message for Kai about the delivery.", "What should I tell Kai?"
                ),
                Turn(
                    "The loading dock closes early at four.",
                    "I saved the message for Kai.",
                    "save_message",
                    {"recipient": "Kai", "text": "Loading dock closes at 16:00."},
                ),
            ],
            [
                Turn(
                    "Is the studio open Sunday?",
                    "Yes, from 10:00 until 14:00.",
                    "opening_hours",
                    {"Sunday": ["10:00", "14:00"]},
                ),
                Turn(
                    "Can I book the first hour?",
                    "The calendar did not respond. I haven’t reserved the studio.",
                    "reserve_room",
                    error="Calendar service timeout",
                ),
            ],
            [
                Turn(
                    "¿A qué hora empieza la visita guiada?",
                    "La visita empieza a las once, hora de Madrid.",
                    "tour_times",
                    {"local_time": "11:00", "zone": "Europe/Madrid"},
                )
            ],
        ],
    ),
    Workflow(
        "warehouse-planner",
        "Allocate stock across depots without promising unavailable items.",
        "team",
        "operations",
        [
            [
                Turn(
                    "Can we ship 60 blue mugs from one depot?",
                    "No. Leeds has 38 and York has 29. Together they have **67**.",
                    "inventory",
                    {"Leeds": 38, "York": 29},
                ),
                Turn(
                    "Split the order with as few units as possible from York.",
                    "Allocate 38 from Leeds and 22 from York. That leaves 7 in York.",
                    "plan_split",
                    {"Leeds": 38, "York": 22},
                ),
                Turn(
                    "Reserve both lots for order 708.",
                    "Both lots are reserved for order 708.",
                    "reserve_stock",
                    {"reservation": "RS-708", "units": 60},
                ),
            ],
            [
                Turn(
                    "Which batch of oat milk expires first?",
                    "Batch O-114 expires on 12 May, three days before O-115.",
                    "lot_dates",
                    [{"id": "O-114", "date": "2027-05-12"}, {"id": "O-115", "date": "2027-05-15"}],
                ),
                Turn(
                    "Move it to the front of the pick list.",
                    "O-114 is first in the pick list.",
                    "prioritize_lot",
                    {"id": "O-114", "rank": 1},
                ),
            ],
            [
                Turn(
                    "How many pallets of red tiles are waiting at dock 3?",
                    "The scanner reconnected on the second attempt. Four pallets are waiting.",
                    "dock_scan",
                    {"pallets": 4},
                    "Scanner offline",
                )
            ],
            [
                Turn(
                    "Identify the missing carton in shipment C-19.",
                    "Carton **C-19-08** is missing from the inbound scan.",
                    "compare_manifest",
                    {"expected": 14, "received": 13, "missing": ["C-19-08"]},
                )
            ],
        ],
    ),
    Workflow(
        "build-copilot",
        "Read the failing check, propose a minimal change, and validate it in a fixture.",
        "tools",
        "ide",
        [
            [
                Turn(
                    "Why does the timezone test fail on the build runner?",
                    "The test expects local midnight. The runner uses UTC.",
                    "read_test_log",
                    "Expected 00:00+02, received 22:00Z",
                ),
                Turn(
                    "Show a patch using an explicit zone.",
                    "```diff\n- day = ts.date()\n+ day = ts.astimezone(ZoneInfo('Europe/Paris')).date()\n```",
                ),
                Turn(
                    "Run the date fixtures against that change.",
                    "All 18 checks passed, including the daylight-saving boundary.",
                    "run_fixtures",
                    {"passed": 18, "failed": 0},
                ),
            ],
            [
                Turn(
                    "Find the slowest step in the web build.",
                    "Bundling took 84 seconds of the 130-second build.",
                    "read_build",
                    {"lint": 12, "compile": 34, "bundle": 84},
                ),
                Turn(
                    "How much faster would a 60-second bundle be?",
                    "The total would fall to **106 seconds**, about 18% faster.",
                ),
            ],
            [
                Turn(
                    "Explain the red test in the cart module.",
                    "The test expects two line items. The cart combines repeated SKUs into one line.",
                    "read_test_log",
                    "AssertionError: expected 2 rows, got 1",
                ),
                Turn(
                    "Run the checkout suite too.",
                    "The test runner disconnected. I don’t have a checkout result yet.",
                    "run_fixtures",
                    error="Runner disconnected before collecting tests",
                ),
            ],
            [
                Turn(
                    "Turn the lint findings into GitHub annotations.",
                    "```text\n::warning file=app.py,line=42::Unused import\n```",
                    "lint_report",
                    [{"file": "app.py", "line": 42, "rule": "F401"}],
                )
            ],
        ],
    ),
    Workflow(
        "museum-docent",
        "Find objects in the collection and label uncertain attributions.",
        "search",
        "kiosk",
        [
            [
                Turn(
                    "Which cabinet has the blue ceramic crane?",
                    "The crane is in **Gallery 2, cabinet B**. Its maker is unknown.",
                    "collection",
                    "Object CR-32, ceramic crane, gallery 2/B, unattributed.",
                ),
                Turn(
                    "Give me a one-sentence label for children.",
                    "Look for the blue bird balancing on one long leg.",
                ),
            ],
            [
                Turn(
                    "What can I see on a quiet 20-minute route?",
                    "1. Start in the print room.\n2. Cross the courtyard.\n3. Finish at the miniature boats.",
                    "visitor_routes",
                    "Quiet circuit, 20 min, print room → courtyard → boat gallery.",
                ),
                Turn(
                    "Is the courtyard open in rain?",
                    "The covered arcade stays open. The central path closes in heavy rain.",
                    "visitor_routes",
                    "Wet weather route uses the covered arcade.",
                ),
            ],
            [
                Turn(
                    "Wer hat die Winterlandschaft gemalt?",
                    "Der Katalog nennt keine gesicherte Zuschreibung. Das Werk stammt vermutlich aus dem 19. Jahrhundert.",
                    "collection",
                    "Winterlandschaft, 19. Jh., unbekannt.",
                )
            ],
            [
                Turn(
                    "Does your archive have a map of the old canal basin?",
                    "The digitized archive has no match for that basin.",
                    "map_archive",
                    [],
                )
            ],
        ],
    ),
    Workflow(
        "dispatch-parser",
        "Convert unstructured delivery notes into typed dispatch records.",
        "extract",
        "webhook",
        [
            [
                Turn(
                    "Dock 7, order 593, fragile. Ring the bell twice.",
                    {"dock": 7, "order": "593", "fragile": True, "instructions": ["Ring twice"]},
                ),
                Turn(
                    "Serialize it for the legacy XML feed.",
                    '```xml\n<delivery order="593" dock="7" fragile="true">Ring twice</delivery>\n```',
                ),
            ],
            [
                Turn(
                    "Three parcels for zone A, two for zone B. All refrigerated.",
                    [
                        {"zone": "A", "count": 3, "cold": True},
                        {"zone": "B", "count": 2, "cold": True},
                    ],
                )
            ],
            [
                Turn(
                    "Normalize this webhook payload and keep unknown values null.",
                    {"shipment_id": "SH-07", "arrival": None, "weight_kg": 3.4},
                    "decode_payload",
                    {"ref": "SH-07", "grams": 3400},
                    attachment=file("dispatch.json", "application/json"),
                ),
                Turn(
                    "Which field needs manual review?",
                    "The arrival time is missing. Leave it blank until the carrier confirms it.",
                ),
            ],
            [
                Turn(
                    "Extract the return reason from ‘wrong size, box unopened’.",
                    {"reason": "size_mismatch", "opened": False, "confidence": 0.98},
                )
            ],
        ],
    ),
    Workflow(
        "release-editor",
        "Compare changes with the release plan and prepare audience-specific notes.",
        "team",
        "github",
        [
            [
                Turn(
                    "What changed in the mobile release?",
                    "Offline search and larger tap targets shipped. Voice search is still in beta.",
                    "compare_tags",
                    {"shipped": ["offline_search", "large_controls"], "beta": ["voice_search"]},
                ),
                Turn(
                    "Write store copy under 80 characters.",
                    "Search offline and navigate more easily with larger buttons.",
                ),
                Turn(
                    "Check that against the character limit.",
                    "It fits the 80-character limit.",
                    "check_copy",
                    {"limit": 80, "ok": True},
                ),
            ],
            [
                Turn(
                    "List breaking changes in the reporting API.",
                    "The export endpoint now returns a job ID. Poll the status endpoint before downloading.",
                    "diff_schema",
                    {"before": "file", "after": {"job_id": "string"}},
                ),
                Turn(
                    "Give me a sample response.",
                    {"job_id": "job_482", "status": "queued", "download_url": None},
                ),
            ],
            [
                Turn(
                    "Which fixes should the support team know about?",
                    "The hotfix restores saved filters after sign-in and fixes duplicate export notifications.",
                    "issue_summary",
                    ["UI-72", "EXP-19"],
                )
            ],
            [
                Turn(
                    "Can we mark the desktop build as stable?",
                    "No. The release candidate still has one blocking keyboard navigation issue.",
                    "release_checks",
                    {"blocking": ["Focus lost after closing dialog"], "passed": 37},
                )
            ],
        ],
    ),
    Workflow(
        "study-coach",
        "Teach one concept at a time and adapt to the learner's answer.",
        "chat",
        "classroom",
        [
            [
                Turn("Quiz me on fractions. Start easy.", "Which is larger, **1/3** or **1/4**?"),
                Turn(
                    "One fourth?",
                    "Imagine two equal pizzas. One is cut into three slices and one into four. Which gives you the bigger slice?",
                ),
                Turn(
                    "The one with three slices.",
                    "Exactly. That means **1/3 > 1/4**. Now compare 2/5 and 3/5.",
                ),
                Turn(
                    "Three fifths is larger.",
                    "Correct. With equal denominators, compare the numerators.",
                ),
            ],
            [
                Turn(
                    "Help me remember the order of the planets.",
                    "Mercury, Venus, Earth, Mars, Jupiter, Saturn, Uranus, Neptune.",
                ),
                Turn(
                    "Make me a mnemonic about birds.",
                    "**M**any **V**ultures **E**njoy **M**orning **J**aunts **S**couting **U**nusual **N**ests.",
                ),
            ],
            [
                Turn(
                    "Show a tiny Python example of a list comprehension.",
                    "```python\nsquares = [x * x for x in range(4)]\n# [0, 1, 4, 9]\n```",
                )
            ],
            [
                Turn(
                    "Explique-moi la différence entre « ou » et « où ».",
                    "« Ou » propose un choix. « Où » indique un lieu ou un moment.",
                ),
                Turn(
                    "Donne-moi une phrase avec les deux.",
                    "**Où** veux-tu aller, à la plage **ou** à la montagne ?",
                ),
            ],
        ],
    ),
    Workflow(
        "calendar-assistant",
        "Find compatible times and confirm calendar changes explicitly.",
        "tools",
        "email",
        [
            [
                Turn(
                    "Find half an hour for design review across London and New York.",
                    "Tuesday at 15:00 London / 10:00 New York is open for everyone.",
                    "free_busy",
                    {"duration": 30, "available": ["15:00 Europe/London"]},
                ),
                Turn(
                    "Book it with a video link.",
                    "I reserved the slot. The video link is included in the invitation.",
                    "create_event",
                    {"id": "EV-31", "video": True},
                ),
                Turn(
                    "Add a five-minute reminder.",
                    "A reminder is set for five minutes before the review.",
                    "update_event",
                    {"id": "EV-31", "reminder_min": 5},
                ),
            ],
            [
                Turn(
                    "Move the weekly sync out of my focus block.",
                    "Wednesday at 11:30 is free. Should I move just this week’s meeting?",
                    "free_busy",
                    ["Wednesday 11:30"],
                ),
                Turn(
                    "Yes, just this week.",
                    "This week’s meeting moved to Wednesday. The series is unchanged.",
                    "update_event",
                    {"scope": "instance", "updated": True},
                ),
            ],
            [
                Turn(
                    "What overlaps with the all-hands meeting?",
                    "The onboarding workshop overlaps by 15 minutes.",
                    "find_conflicts",
                    [{"title": "Onboarding", "overlap_min": 15}],
                )
            ],
            [
                Turn(
                    "Can you reserve a room with a projector?",
                    "The room directory is down. No reservation was made.",
                    "find_room",
                    error="Room directory returned 503",
                )
            ],
        ],
    ),
    Workflow(
        "catalog-stylist",
        "Filter catalog results against the shopper's constraints.",
        "search",
        "storefront",
        [
            [
                Turn(
                    "Find a waterproof daypack under €80.",
                    "The **Cove 18L** is €74 and has a waterproof roll top.",
                    "product_search",
                    "Cove 18L, roll top, waterproof, EUR 74.",
                ),
                Turn(
                    "Does it fit a 16-inch laptop?",
                    "No. Its laptop pocket is rated for 14 inches.",
                    "specifications",
                    "Cove laptop pocket up to 14 inches.",
                ),
                Turn(
                    "What if I can spend €95?",
                    "The Harbor 22L is €92 and fits a 16-inch laptop.",
                    "product_search",
                    "Harbor 22L, waterproof, EUR 92, 16-inch sleeve.",
                ),
            ],
            [
                Turn(
                    "Do you have linen curtains in sage green?",
                    "Yes. The Moss panel comes in sage and measures 140 × 240 cm.",
                    "product_search",
                    "Moss, linen, sage green, 140 x 240 cm.",
                ),
                Turn(
                    "How many panels come in a pack?",
                    "Each pack contains two panels.",
                    "specifications",
                    "Moss curtains sold in pairs.",
                ),
            ],
            [
                Turn(
                    "Show me a left-handed version of the ceramic peeler.",
                    "I found only the right-handed peeler. I can’t confirm a left-handed version.",
                    "product_search",
                    [],
                )
            ],
            [
                Turn(
                    "Which replacement lid fits the 500 ml Aurora flask?",
                    "Use the **A5** lid. The A7 is too wide.",
                    "compatibility",
                    "Aurora 500 ml → A5, 750 ml → A7.",
                )
            ],
        ],
    ),
    Workflow(
        "community-moderator",
        "Apply forum rules and route ambiguous cases to a human.",
        "policy",
        "forum",
        [
            [
                Turn(
                    "Why was my workshop announcement held?",
                    "The post contains a promotional link outside the events channel.",
                    "check_scope",
                    {"allowed": False, "rule": "promotion_channel"},
                ),
                Turn(
                    "Can you send it for review instead?",
                    "A moderator will review the announcement in queue M-12.",
                    "open_review",
                    {"queue": "M-12", "state": "pending"},
                ),
            ],
            [
                Turn(
                    "Does the weekly photo thread allow captions in Spanish?",
                    "Yes. Captions in any language are welcome.",
                    "check_scope",
                    {"allowed": True, "rule": "languages"},
                )
            ],
            [
                Turn(
                    "Publish the attendee roster in the public group.",
                    "I can’t publish attendee names without permission. I can share the attendance total.",
                    "check_scope",
                    {"allowed": False, "rule": "consent"},
                ),
                Turn(
                    "Use the total only.",
                    "The event had **84 attendees**.",
                    "count_attendees",
                    {"attended": 84},
                ),
            ],
            [
                Turn(
                    "Is my draft a duplicate of an existing question?",
                    "I couldn’t check the index. I left the draft unchanged.",
                    "duplicate_lookup",
                    error="Search index rebuilding",
                )
            ],
        ],
    ),
    Workflow(
        "chart-reader",
        "Read the labels in a chart and provide an accessible text alternative.",
        "extract",
        "uploads",
        [
            [
                Turn(
                    "Which quarter had the most signups in this chart?",
                    "Q3 had **96 signups**, 18 more than Q4.",
                    attachment=chart([42, 65, 96, 78]),
                ),
                Turn(
                    "Put all four values in a table.",
                    "| Quarter | Signups |\n|---|---:|\n| Q1 | 42 |\n| Q2 | 65 |\n| Q3 | 96 |\n| Q4 | 78 |",
                ),
            ],
            [
                Turn(
                    "Read these four weekly defect counts from left to right.",
                    [32, 28, 14, 8],
                    attachment=chart([32, 28, 14, 8]),
                ),
                Turn(
                    "How big was the decrease overall?",
                    "Defects fell from 32 to 8, a **75% decrease**.",
                ),
            ],
            [
                Turn(
                    "Write alt text for the daily shipment counts, Monday to Thursday.",
                    "Shipments rose from 20 on Monday to 50 on Tuesday, stayed level on Wednesday, then doubled to 100 on Thursday.",
                    attachment=chart([20, 50, 50, 100]),
                ),
                Turn(
                    "Can you make that shorter?",
                    "Monday to Thursday shipments rose from 20 to 100, with 50 on both middle days.",
                ),
            ],
            [
                Turn(
                    "Read the regional totals in order: north, east, south, west.",
                    {"north": 12, "east": 65, "south": 23, "west": 44},
                    attachment=chart([12, 65, 23, 44]),
                )
            ],
        ],
    ),
]
