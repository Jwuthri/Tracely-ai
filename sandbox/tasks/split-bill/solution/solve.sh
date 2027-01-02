#!/bin/bash
set -e
cd /app
python3 - <<'PY'
from pathlib import Path

till = Path("till.py")
till.write_text(till.read_text().replace(
    "    return [round(total / guests)] * guests",
    "    share, left = divmod(total, guests)\n    return [share + 1] * left + [share] * (guests - left)",
))
PY
rm legacy_till.py
pytest -q
