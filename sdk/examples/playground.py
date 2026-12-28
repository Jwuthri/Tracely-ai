"""No external model required. Set TRACELY_KEY to watch from your workspace."""

import tracely_sdk as tr

data = tr.dataset(
    "support",
    [
        {"input": " Refund ", "expected": "refund", "category": "Returns"},
        {"input": "ORDER", "expected": "order", "category": "Orders"},
        {"input": "Track  ", "expected": "track", "category": "Orders"},
    ],
)


def agent_v1(text):
    return text.lower()


def agent_v2(text):
    return text.strip().lower()


trial = tr.experiment(
    dataset=data,
    targets=[agent_v1, agent_v2],
    evaluators=["correctness", "safety", "cost"],
    concurrency=4,
).run()

print(trial.compare()["fixed"], "fixed")
trial.open()
