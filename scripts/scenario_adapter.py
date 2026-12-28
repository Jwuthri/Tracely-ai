"""Decision-only example. The runner owns all simulated tools."""

import json
import sys

observation = json.load(sys.stdin)
print("keyed" if observation["tool"] in {"Charge", "Refund"} else "execute")
