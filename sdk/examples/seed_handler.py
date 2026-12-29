"""Seed a production trace where a tool errors AND the agent crashes (mishandles it) — the
canonical 'error-handling regression'. Promoting it mints a case with allow_tool_errors=True, so
a graceful fix (run_handles) can go GREEN while the crashing agent (run_crashes) FAILs.

    TRACELY_API=http://localhost:8088 uv run python sdk/examples/seed_handler.py
"""

from __future__ import annotations

import os

import tracely_sdk as tracely

from pathlib import Path

from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(_PROJECT_ROOT / ".env", override=True)  # provider keys from the repo-root .env


API = os.environ.get("TRACELY_API", "http://localhost:8000")
KEY = os.environ.get("TRACELY_KEY", "tracely_dev_key")

tracely.init(endpoint=API, api_key=KEY, service_name="handler", env="prod")

with tracely.trace(example=os.path.basename(__file__)), tracely.agent("handler") as a:
    tracely.set_io(a, input="what's the weather in SF?", output="<crashed: unhandled tool error>")
    with tracely.llm("gpt-4o") as g:
        tracely.set_io(
            g,
            input=[
                {"role": "system", "content": "Use get_weather for current conditions."},
                {"role": "user", "content": "what's the weather in SF?"},
            ],
            output={
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call_sf",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": '{"city":"SF"}'},
                    }
                ],
            },
        )
    with tracely.tool("get_weather") as s:
        tracely.set_io(s, input={"city": "SF"}, output={"error": "upstream timeout"})
        tracely.error(s, "upstream timeout")  # the tool failed...
    tracely.error(a, "unhandled tool error: upstream timeout")  # ...and the agent crashed
    trace_id = format(a.get_span_context().trace_id, "032x")

tracely.flush()
print("trace_id:", trace_id)
