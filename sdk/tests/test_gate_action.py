"""The gate action may skip only where GitHub withholds secrets; elsewhere an empty one must fail."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ACTION = Path(__file__).parents[2] / ".github/actions/tracely-gate/action.yml"


@pytest.mark.parametrize("withheld, code", [("true", 0), ("false", 2)])
def test_missing_secret(withheld, code):
    steps = yaml.safe_load(ACTION.read_text())["runs"]["steps"]
    step = next(s for s in steps if "SECRETS_WITHHELD" in (s.get("env") or {}))
    env = {"PATH": os.environ["PATH"], "TRACELY_API": "", "TRACELY_KEY": "", "SECRETS_WITHHELD": withheld}
    r = subprocess.run(["bash", "-c", step["run"]], env=env, capture_output=True, text=True)
    assert r.returncode == code, r.stdout + r.stderr


def test_audit_mode_passes_its_inputs_as_arguments(tmp_path):
    """A name is the user's text: with spaces, quotes or a leading dash it stays one argument."""
    fake = tmp_path / "tracely"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    fake.chmod(0o755)
    steps = yaml.safe_load(ACTION.read_text())["runs"]["steps"]
    step = next(s for s in steps if "SECRETS_WITHHELD" in (s.get("env") or {}))
    env = {**{k: "" for k in step["env"]}, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TRACELY_API": "a",
           "TRACELY_KEY": "k", "MODE": "audit"}

    def run(**over):
        return subprocess.run(["bash", "-c", step["run"]], env={**env, **over}, capture_output=True, text=True)

    r = run(AUDIT='-Refund "$(id)" safety', SYSTEM_PROMPT_FILE="my prompt.md", MAX_RATE="0.1", MIN_CONVERSATIONS="5")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "audit", "--system-prompt-file", "my prompt.md", "--max-rate", "0.1", "--min-conversations", "5",
        "--", '-Refund "$(id)" safety']
    assert run(AUDIT="x").stdout.splitlines() == ["audit", "--", "x"]
    assert run().returncode == 2  # no audit named


def test_simulate_endpoint_url_is_passed_through_and_empty_is_not_hidden(tmp_path):
    fake = tmp_path / "tracely"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    fake.chmod(0o755)
    action = yaml.safe_load(ACTION.read_text())
    step = next(s for s in action["runs"]["steps"] if "SECRETS_WITHHELD" in (s.get("env") or {}))
    env = {**{k: "" for k in step["env"]}, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TRACELY_API": "a",
           "TRACELY_KEY": "k", "MODE": "simulate", "AGENT": "bot", "GATE_ENV": "ci"}

    def run(url):
        r = subprocess.run(["bash", "-c", step["run"]], env={**env, "ENDPOINT_URL": url}, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout.splitlines()

    base = ["simulate", "--env", "ci", "--agent", "bot"]
    assert run(action["inputs"]["endpoint-url"]["default"]) == base
    assert run("https://x.test/$(id)") == [*base, "--endpoint-url", "https://x.test/$(id)"]
    assert run("") == [*base, "--endpoint-url", ""]
