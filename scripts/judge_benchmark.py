"""Compare trusted Python judge adapters on labelled, approved examples."""

import argparse
import json
import math
import subprocess
import sys
import time
from pathlib import Path


def run(cases, judges, budget):
    if not isinstance(cases, list) or not 1 <= len(cases) <= 1000:
        raise ValueError("Expected 1–1000 cases")
    if not 2 <= len(judges) <= 8 or len(cases) * len(judges) * 3 > budget:
        raise ValueError("Choose 2–8 judges and explicitly allow three calls per case and judge")
    for item in cases:
        if (
            item.get("approved") is not True
            or type(item.get("truth")) is not bool
            or any(
                not isinstance(item.get(f), str) or not item[f].strip()
                for f in ("risk", "evidence")
            )
            or len(item["risk"]) > 100
        ):
            raise ValueError("Each example needs approval, risk, evidence and a boolean truth")
    rows = []
    for item in cases:
        votes = {}
        for name, path in judges.items():
            decisions = []
            costs = []
            elapsed = 0
            for choices in (["flag", "clear"], ["clear", "flag"], ["flag", "clear"]):
                request = json.dumps(
                    dict(risk=item["risk"], evidence=item["evidence"], choices=choices)
                )
                start = time.monotonic()
                proc = subprocess.run(
                    [sys.executable, str(path)],
                    input=request,
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=True,
                )
                elapsed += (time.monotonic() - start) * 1000
                answer = json.loads(proc.stdout)
                cost = answer.get("usd")
                if (
                    type(answer.get("index")) is not int
                    or answer["index"] not in (0, 1)
                    or type(cost) not in (int, float)
                    or not math.isfinite(cost)
                    or cost < 0
                ):
                    raise ValueError("Expected index 0 or 1 and a nonnegative dollar cost")
                decisions.append(choices[answer["index"]] == "flag")
                costs.append(cost)
            votes[name] = dict(
                flag=decisions[0],
                swapped=decisions[1],
                repeat=decisions[2],
                usd=sum(costs),
                ms=elapsed,
            )
        rows.append(dict(risk=item["risk"], truth=item["truth"], votes=votes))
    return dict(schema="tracely.judges.v1", rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--judge", action="append", required=True, help="Name=trusted.py")
    parser.add_argument("--max-calls", type=int, required=True)
    args = parser.parse_args()
    judges = {}
    for spec in args.judge:
        name, _, path = spec.partition("=")
        if (
            not name.strip()
            or len(name) > 100
            or name in judges
            or not path.endswith(".py")
            or not Path(path).is_file()
        ):
            parser.error("Supply distinct Name=trusted.py adapters")
        judges[name] = Path(path).resolve()
    print(
        json.dumps(run(json.loads(args.cases.read_text()), judges, args.max_calls), allow_nan=False)
    )


if __name__ == "__main__":
    main()
