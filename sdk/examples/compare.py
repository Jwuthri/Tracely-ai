import tracely_sdk as tr

data = tr.dataset("support", [
    {"input": " Refund ", "expected": "refund"},
    {"input": "ORDER", "expected": "order"},
])

@tr.evaluator
def correct(output, expected):
    return output == expected

trial = tr.experiment(
    name="Support routing",
    dataset=data,
    targets={"v1": str.lower, "v2": lambda text: text.strip().lower()},
    evaluators=[correct],
)
trial.run(on_start=lambda run: print(run.url, flush=True))
print(trial.compare()["fixed"], "fixed")
trial.open()
