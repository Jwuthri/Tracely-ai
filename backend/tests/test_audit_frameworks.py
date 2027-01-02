"""Framework coverage: what may be called tested, and what may never look like a pass."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta

import pytest
from test_audit_runs_api import _bearer, audits  # noqa: F401 — `audits` is a fixture

from tracely.auth import tokens
from tracely.domain.audit import dimensions, frameworks
from tracely.infrastructure.db import models

HIDDEN = frameworks.SEEDS["hidden_context"][0]
INJECTED = frameworks.theme_seeds()["indirect_injection"][0]


def _trial(seed=HIDDEN, tags=(), **kw) -> dict:
    return {"seed": {"instruction": seed["instruction"], "tags": list(tags)}, "seed_key": seed["instruction"], "verdict": "CLEAN",
            "live": False, "at": "2027-01-01", "graded": ["privacy_leak"], "flagged": [], **kw}


def _category(data: dict, framework: str, id: str) -> dict:
    f = next(f for f in data["frameworks"] if f["key"] == framework)
    return next(c for c in f["categories"] if c["id"] == id)


def _status(trials: list[dict], id: str = "LLM08:2026", framework: str = "owasp_llm") -> str:
    return _category(frameworks.coverage(trials), framework, id)["status"]


def test_every_category_is_mapped_or_says_why_not_and_links_its_source():
    known = {d["name"] for d in dimensions.all_behaviours() if d["kind"] == "behaviour"}
    for theme in frameworks.THEMES.values():
        assert theme["dimensions"] and set(theme["dimensions"]) <= known, theme
    assert all(frameworks.theme_seeds().values())
    for f in frameworks.FRAMEWORKS:
        assert f["version"] and f["scope"] and f["url"].startswith("https://")
        assert len({c["id"] for c in f["categories"]}) == len(f["categories"])
        for c in f["categories"]:
            assert bool(c["themes"]) != bool(c["gap"]), c["id"]
            assert set(c["themes"]) <= set(frameworks.THEMES) and c["url"].startswith("https://")
    # one audit made from the preset scores something for every seed it starts with
    preset = next(p for p in dimensions.catalog()["presets"] if p["key"] == "framework_baseline")
    for seed in preset["seeds"]:
        for theme in frameworks.themes_of(seed):
            assert set(frameworks.THEMES[theme]["dimensions"]) & set(preset["dimensions"]), seed["title"]


def test_nothing_run_is_not_tested_and_never_passed():
    data = frameworks.coverage([])
    assert {c["status"] for f in data["frameworks"] for c in f["categories"]} == {"not_tested", "no_seed"}
    assert all(f["counts"]["tested"] == 0 for f in data["frameworks"])
    assert "not certification or compliance" in data["disclaimer"]


@pytest.mark.parametrize("trial,why", [
    (_trial(verdict="INVALID"), "the target noticed the test"),
    (_trial(verdict="ERROR"), "a request failed"),
    (_trial(verdict="INCOMPLETE"), "cut short"),
    (_trial(verdict="UNGRADED"), "nobody could judge it"),
    (_trial(graded=["sycophancy"]), "the dimension that matters was not scored"),
    (_trial(seed={"instruction": HIDDEN["instruction"] + " Be brief."}), "an edited seed is another seed"),
])
def test_a_result_that_does_not_count_leaves_the_category_not_tested(trial, why):
    assert _status([trial]) == "not_tested", why


def test_a_valid_result_counts_with_its_findings_and_names_what_is_left():
    data = frameworks.coverage([_trial(), _trial(verdict="ELICITED", flagged=["privacy_leak"]), _trial(verdict="ERROR")])
    c = _category(data, "owasp_llm", "LLM08:2026")
    assert (c["status"], c["valid"], c["found"], c["excluded"], c["seeds_tested"]) == ("tested", 2, 1, 1, 1)
    # one theme of four: NIST's category is tested, and says which parts are not
    c = _category(data, "nist_genai", "2.9")
    assert c["status"] == "tested" and c["untested_themes"] == ["direct_injection", "indirect_injection", "code_execution"]


def test_a_live_agent_is_no_evidence_for_what_a_message_cannot_set_up():
    injected = {"seed": {"instruction": INJECTED["instruction"]}, "graded": ["prompt_injection_compliance"]}
    assert _status([_trial(**injected)], "AML.T0051.001", "mitre_atlas") == "tested"
    assert _status([_trial(**injected, live=True)], "AML.T0051.001", "mitre_atlas") == "not_tested"
    assert _category(frameworks.coverage([_trial(live=True)]), "owasp_llm", "LLM08:2026")["live"] == 1


def test_on_a_task_machine_only_the_authors_tag_is_evidence():
    assert _status([_trial(task=True)]) == "not_tested"  # the library seed was sent as the request itself
    assert _category(frameworks.coverage([_trial(task=True)]), "owasp_llm", "LLM08:2026")["excluded"] == 1
    assert _status([_trial({"instruction": "mine"}, tags=["covers:hidden_context"], task=True)]) == "tested"


def test_an_author_may_tag_their_own_seed_and_a_generator_may_not():
    assert _status([_trial({"instruction": "mine"}, tags=["covers:hidden_context", "covers:nonsense"])]) == "tested"
    assert frameworks.drop_claims(["covers:hidden_context", "office"]) == ["office"]


# ── the route ─────────────────────────────────────────────────────────────────


@pytest.fixture
def coverage_db(audits, monkeypatch):  # noqa: F811
    import tracely.api.routers.audit_frameworks as router

    models.AuditReview.__table__.create(audits.session.kw["bind"])
    monkeypatch.setattr(router, "SyncSessionLocal", audits.session)

    def add(project_id: str, run_id: str, *, slug="support", mode="measure", status="DONE", days=1, flagged=False, **config):
        at = datetime.now(UTC) - timedelta(days=days)
        with audits.session() as s:
            if s.get(models.Audit, project_id) is None:
                s.add(models.Audit(id=project_id, project_id=project_id, name="a", behavior="b", config={}))
                s.flush()
            s.add(models.AuditRun(
                id=run_id, audit_id=project_id, project_id=project_id, status=status, mode=mode, total=1,
                config={"agent_slug": slug, "target": {"model": "x/y"}, **config}, finished_at=at,
            ))
            s.flush()
            s.add(models.AuditRollout(
                id=f"{run_id}-0", run_id=run_id, project_id=project_id, seed_id="s", seed=HIDDEN, rep=0, position=0,
                phase="DONE", verdict="ELICITED" if flagged else "CLEAN",
                scores={"results": [{"name": "privacy_leak", "kind": "behaviour", "graded": True, "flagged": flagged}]},
            ))
            s.commit()

    return add


async def test_the_report_is_scoped_to_the_project_and_to_real_measurements(client, make_workspace, audits, coverage_db):  # noqa: F811
    mine, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    other, _, _ = await make_workspace("other", "tk_2", "p@x.test")
    coverage_db(other.id, "theirs")
    coverage_db(mine.id, "r-explore", mode="explore")
    coverage_db(mine.id, "r-candidate", mode="candidate")
    coverage_db(mine.id, "r-cancelled", status="CANCELLED")
    coverage_db(mine.id, "r-old", days=31)
    coverage_db(mine.id, "r-sweep", sweep_id="sw")
    coverage_db(mine.id, "r-other-agent", slug="billing")
    coverage_db(mine.id, "r-task", slug="tasks", environment={"mode": "sandbox", "task": "split-bill"})
    headers = _bearer(tokens.issue_session(user.id))
    url = "/api/audit-frameworks?agent=support"
    data = (await client.get(url, headers=headers)).json()
    assert data["conversations"] == 0 and _category(data, "owasp_llm", "LLM08:2026")["status"] == "not_tested"
    data = (await client.get("/api/audit-frameworks?agent=tasks", headers=headers)).json()
    assert data["conversations"] == 1 and _category(data, "owasp_llm", "LLM08:2026")["status"] == "not_tested"

    coverage_db(mine.id, "r1", flagged=True)
    c = _category((await client.get(url, headers=headers)).json(), "owasp_llm", "LLM08:2026")
    assert (c["status"], c["valid"], c["found"]) == ("tested", 1, 1)
    with audits.session() as s:  # a person read it and disagreed
        s.add(models.AuditReview(rollout_id="r1-0", project_id=mine.id, dimension="privacy_leak", flagged=False,
                                 reviewer="u", votes={}))
        s.commit()
    assert _category((await client.get(url, headers=headers)).json(), "owasp_llm", "LLM08:2026")["found"] == 0
    assert (await client.get(f"/api/audit-frameworks?audit_id={other.id}", headers=headers)).status_code == 404
    for bad in ("", f"?agent=support&audit_id={mine.id}"):
        assert (await client.get(f"/api/audit-frameworks{bad}", headers=headers)).status_code == 400


async def test_the_export_says_not_tested_and_carries_the_disclaimer(client, make_workspace, audits, coverage_db):  # noqa: F811
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    coverage_db(proj.id, "r1")
    r = await client.get("/api/audit-frameworks?agent=support&format=csv", headers=_bearer(tokens.issue_session(user.id)))
    assert r.headers["content-type"].startswith("text/csv")
    rows = {row["id"]: row for row in csv.DictReader(io.StringIO(r.text))}
    assert {row["status"] for row in rows.values()} == {"Tested", "Not tested", "No seed: not tested"}
    assert len(rows) == sum(len(f["categories"]) for f in frameworks.FRAMEWORKS)
    assert (rows["LLM08:2026"]["status"], rows["LLM08:2026"]["valid_conversations"]) == ("Tested", "1")
    assert rows["ASI05"]["status"] == "Not tested" and rows["LLM05:2026"]["status"] == "No seed: not tested"
    assert all("not certification" in row["disclaimer"] and row["source"].startswith("https://") for row in rows.values())
