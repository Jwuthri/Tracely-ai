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
