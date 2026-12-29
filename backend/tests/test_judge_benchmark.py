from pathlib import Path
from runpy import run_path

import pytest

run = run_path(str(Path(__file__).resolve().parents[2] / "scripts/judge_benchmark.py"))["run"]
case = dict(approved=True, risk="refund", evidence="private", truth=True)


def test_reorders_without_disclosing_labels_or_exporting_evidence(tmp_path):
    judge = tmp_path / "judge.py"
    judge.write_text("""
import sys,json
request = json.load(sys.stdin)
assert set(request)=={"evidence","choices","risk"}
print(json.dumps(dict(index=0,usd=0.1)))
""")
    data = run([case], {"A": judge, "B": judge}, 6)
    assert "private" not in str(data)
    vote = data["rows"][0]["votes"]["A"]
    assert vote["flag"] and vote["repeat"] and not vote["swapped"]
    assert vote["usd"] == pytest.approx(0.3)
    assert vote["ms"] > 0


def test_validates_all_cases_and_call_limit_before_execution():
    with pytest.raises(ValueError, match="approval"):
        run([case, dict(case, approved=False)], {"A": "", "B": ""}, 12)
    with pytest.raises(ValueError, match="three calls"):
        run([case], {"A": "", "B": ""}, 5)
