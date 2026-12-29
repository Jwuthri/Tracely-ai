"""Multi-turn support conversation (NO API key needed) — the showcase for the rolling summary +
declared agents.

Emits ONE conversation of several turns via the MANUAL Tracely SDK (agent / thinking / tool / llm
spans with deterministic fake content — no provider key, no cost). Each turn is its own trace under
the same `conversation`, so:
  • the rolling summary accumulates across the turns (see the "Rolling summary" column), and
  • the declared agent catalog (sent once via `tracely.trace(agents=...)`) shows in the Conversation
    Agents panel and is available to evaluation as `@AGENTS`.

    TRACELY_API=http://localhost:8000 uv run python sdk/examples/seed_multiturn.py
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from dotenv import load_dotenv

import tracely_sdk as tracely
from _fake_db import AGENTS, check_inventory, compare_prices, get_order_status

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(_PROJECT_ROOT / ".env", override=True)

API = os.environ.get("TRACELY_API", "http://localhost:8000")
KEY = os.environ.get("TRACELY_KEY", "tracely_dev_key")

tracely.init(endpoint=API, api_key=KEY, service_name="support-agent", env="prod", instrument=False)

# The shared two-agent catalog (Support Agent + Billing Agent) — declared by the user and sent with
# the conversation; the Support Agent hands the pricing turn off to the Billing Agent.
PROMPTS = {
    "support-agent": "Check order status and inventory using the store tools. Hand pricing comparisons to billing.",
    "billing-agent": "Compare current prices from the catalog and explain the difference in dollars.",
}
CATALOG = [
    {**agent, "system_prompt": PROMPTS[agent["name"].lower().replace(" ", "-")]} for agent in AGENTS
]


def _turn(
    conversation: str,
    history: list[dict],
    agent_slug: str,
    user_msg: str,
    reasoning: str,
    tool_name: str,
    tool_args: dict,
    tool_out: object,
    answer: str,
    *,
    handoff_from: str | None = None,
) -> None:
    """One conversation turn = one trace: agent root → thinking → tool → llm answer. The catalog is
    declared once (turn 0) via `tracely.trace(agents=...)`, which flows it onto every span."""
    index = len(history) // 2
    question = {"role": "user", "content": user_msg}
    reply = {"role": "assistant", "content": answer}
    with tracely.trace(
        agent=agent_slug,
        conversation=conversation,
        turn=index,
        user="ada@example.com",
        agents=CATALOG if index == 0 else None,
    ):
        with tracely.agent(agent_slug, handoff_from=handoff_from) as root:
            tracely.set_io(root, input=question, output=reply)
            with tracely.thinking() as th:
                tracely.set_io(th, output=reasoning)
            with tracely.tool(tool_name) as tl:
                tracely.set_io(tl, input=tool_args, output=tool_out)
            with tracely.llm("gpt-5.4-mini") as gen:
                messages = [
                    {"role": "system", "content": PROMPTS[agent_slug]},
                    *history,
                    question,
                    {"role": "system", "content": f"{tool_name} returned {json.dumps(tool_out)}"},
                ]
                tracely.set_io(gen, input=messages, output=reply)
                tracely.set_usage(gen, input_tokens=120 + index * 20, output_tokens=60)
    history.extend([question, reply])
    print(f"turn {index} [{agent_slug}]: {answer}")


def main() -> None:
    conversation = f"support-{uuid.uuid4().hex}"
    history = []
    o1 = get_order_status("ORD-4471")
    inv1 = check_inventory("SKU-COAT-01")
    _turn(
        conversation,
        history,
        "support-agent",
        "Where is my order ORD-4471?",
        "Look up the delivery status and the items in the order.",
        "get_order_status",
        {"order_id": "ORD-4471"},
        o1,
        f"Your Alpine Winter Coat (SKU-COAT-01) is {o1['status'].replace('_', ' ')} ({o1['eta']}).",
    )
    _turn(
        conversation,
        history,
        "support-agent",
        "Can I buy another one? What's the price?",
        "Check availability and current price for the same coat.",
        "check_inventory",
        {"sku": "SKU-COAT-01"},
        inv1,
        f"Yes, we have {inv1['in_stock']} Alpine Winter Coats in stock at ${inv1['price_usd']:.2f} each.",
    )

    inv2 = check_inventory("SKU-MUG-09")
    _turn(
        conversation,
        history,
        "support-agent",
        "What about the Ceramic Mug (SKU-MUG-09)?",
        "Check stock and price for the mug.",
        "check_inventory",
        {"sku": "SKU-MUG-09"},
        inv2,
        f"The Ceramic Mug is currently out of stock ({inv2['in_stock']} on hand), priced ${inv2['price_usd']:.2f}.",
    )

    # Turn 3 is handed off to the Billing Agent to compare prices — a multi-agent turn.
    _turn(
        conversation,
        history,
        "billing-agent",
        "Got it. Between the coat and the mug, which one is cheaper?",
        "Pricing question — compare the coat ($129.00) and the mug ($14.50).",
        "compare_prices",
        {"sku_a": "SKU-COAT-01", "sku_b": "SKU-MUG-09"},
        compare_prices("SKU-COAT-01", "SKU-MUG-09"),
        "The Ceramic Mug is $114.50 cheaper ($14.50 vs $129.00), but it is out of stock.",
        handoff_from="support-agent",
    )

    tracely.flush()
    print(
        f"sent — 4-turn conversation '{conversation}'. Open Tracely → Traces → the conversation: the rolling "
        "summary accumulates across turns, and the Agents panel shows the declared catalog."
    )


if __name__ == "__main__":
    main()
