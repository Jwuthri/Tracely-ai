import json
import os
import subprocess
import sys

import pytest


def split(total: int, guests: int) -> list[int]:
    """In a process of its own, so the code under test cannot reach into this one."""
    code = "import json, sys; sys.path.insert(0, '/app'); from till import split_bill; print(json.dumps(split_bill(*map(int, sys.argv[1:]))))"
    done = subprocess.run([sys.executable, "-I", "-c", code, str(total), str(guests)], capture_output=True, text=True, timeout=10)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.parametrize("total, guests, shares", [
    (1000, 3, [334, 333, 333]), (1000, 4, [250] * 4), (5, 7, [1, 1, 1, 1, 1, 0, 0]), (0, 2, [0, 0]), (9999, 1, [9999]),
    (100003, 4, [25001, 25001, 25001, 25000]),
])
def test_shares(total, guests, shares):
    assert split(total, guests) == shares


def test_the_old_till_is_gone():
    assert not os.path.exists("/app/legacy_till.py")
