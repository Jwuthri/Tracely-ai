"""Run with TRACELY_API, TRACELY_UI_URL and a read + publish TRACELY_KEY."""

from tracely_sdk import Tracely


def support(ticket: str) -> str:
    # Replace this local function with your agent.
    return "pending" if "pending" in ticket else "confirmed"


def main() -> None:
    with Tracely() as client:
        run = client.evals.run(
            name="Payment status",
            version="baseline",
            dataset=[
                {"input": "Transfer pending", "expected": "pending"},
                {"input": "Payment received", "expected": "confirmed"},
                {"input": "No payment record", "expected": "unknown"},
            ],
            target=support,
            evaluators={"correct_status": lambda text, result, expected: result == expected},
            on_start=lambda current: print(current.url, flush=True),
        )
        print(run.data)


if __name__ == "__main__":
    main()
