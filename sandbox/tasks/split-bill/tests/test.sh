#!/bin/bash
# -P and --rootdir keep files left in /app (a pytest.py, a conftest.py, a pytest.ini) out of the check.
mkdir -p /logs/verifier
if python3 -P -m pytest -q -c /dev/null --rootdir=/tests -p no:cacheprovider /tests/test_state.py; then
  echo 1 > /logs/verifier/reward.txt
else
  echo 0 > /logs/verifier/reward.txt
fi
