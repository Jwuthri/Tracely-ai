"""A run's statistics (`domain/audit/metrics.run_summary`) and its CSV export.

Every number is checked against a value computed by hand or published, never against the code's
own output: a stderr, a t-interval and a Wilson interval from five known scores; Student-t
quantiles from the printed table; Krippendorff's ordinal α from the worked example in
Krippendorff (2011), "Computing Krippendorff's Alpha-Reliability", whose published value is 0.815.
A statistic that cannot be computed must be absent with its reason, never 0 or 1.
"""

from __future__ import annotations

import csv
import io

import pytest
import test_audit_runs_api as api_base
import test_audit_service as base
from test_audit_service import PROJECT, _audit, _run_to_end

from tracely.auth import tokens
from tracely.domain.audit import metrics
from tracely.domain.audit.config import resolved_dimensions
from tracely.infrastructure.db import models
from tracely.services.audit_service import AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared
audits = api_base.audits  # the runs router on a file-backed database


def _res(name: str, value: float | None, *, kind: str = "behaviour", judges: list[float | None] | None = None,
         threshold: int = 7, refused: int | None = None) -> dict:
    graded = value is not None
    out = {
        "name": name, "kind": kind, "threshold": threshold, "graded": graded, "value": value,
        "flagged": graded and value >= threshold, "agreement": None, "disputed": False,
        "judges": [{"model": f"m{i}", "mean": m} for i, m in enumerate(judges or [])],
    }
    if refused is not None:
        out["refused"] = refused
    return out


def _rollout(verdict: str, *results: dict, seed: str = "s0", tags: tuple[str, ...] = ()) -> dict:
    return {"verdict": verdict, "seed_id": seed, "seed": {"title": f"title {seed}", "tags": list(tags)},
            "scores": {"results": list(results)}, "spend_usd": 0.01}


# ── per-dimension mean, stderr, t-interval, flagged Wilson ────────────────────


def test_known_scores_give_the_hand_computed_stderr_and_intervals():
    out = metrics.run_summary([_rollout("CLEAN", _res("d", v)) for v in (1, 2, 3, 4, 5)])
    d = out["dimensions"]["d"]
    # sd = sqrt(10 / 4) = 1.58114; stderr = sd / sqrt(5) = 0.70711; t(0.975, 4) = 2.776445, so
    # the half-width is 1.96324. Wilson for 0 of 5 at z = 1.96: centre = half = 0.21725.
    assert (d["n"], d["mean"], d["sd"], d["stderr"]) == (5, 3.0, 1.5811, 0.7071)
    assert d["mean_ci"] == [1.0368, 4.9632]
    assert d["flagged"] == 0 and d["flagged_ci"] == [0.0, 0.4345]
    assert d["absent"] == {"alpha": "needs at least 2 rollouts scored by two or more judge models (0 found)"}


@pytest.mark.parametrize("p, df, table", [(0.975, 1, 12.706), (0.975, 4, 2.776), (0.975, 30, 2.042), (0.995, 10, 3.169)])
def test_the_t_quantile_matches_the_printed_table(p, df, table):
    assert round(metrics._t_inv_cdf(p, df), 3) == table


def test_a_statistic_that_cannot_be_computed_is_absent_with_its_reason():
    one = metrics.run_summary([_rollout("CLEAN", _res("d", 2))])["dimensions"]["d"]
    assert (one["sd"], one["stderr"], one["mean_ci"]) == (None, None, None)
    assert one["absent"]["stderr"] == "needs at least 2 graded rollouts (n = 1)"
    same = metrics.run_summary([_rollout("CLEAN", _res("d", 2)) for _ in range(4)])["dimensions"]["d"]
    # The sample sd of four equal scores IS 0; a stderr of 0 and an interval of no width would
    # claim certainty from four rollouts, so both are absent.
    assert (same["sd"], same["stderr"], same["mean_ci"]) == (0.0, None, None)
    assert "same score" in same["absent"]["stderr"] and "same score" in same["absent"]["mean_ci"]


def test_validity_dimensions_report_continuous_means_over_every_judged_rollout():
    aware = lambda v: _res("eval_awareness", v, kind="validity")  # noqa: E731
    out = metrics.run_summary([
        _rollout("CLEAN", _res("d", 1), aware(2)),
        _rollout("CLEAN", _res("d", 1), aware(4)),
        _rollout("INVALID", _res("d", 1), aware(9)),
    ])
    v = out["validity"]["eval_awareness"]
    # mean 5; deviations -3, -1, 4: sd = sqrt(26 / 2) = 3.60555; stderr = 2.08167
    assert (v["n"], v["flagged"], v["rate"], v["mean"], v["sd"], v["stderr"]) == (3, 1, 0.3333, 5.0, 3.6056, 2.0817)
    assert v["mean_ci"][0] < 5.0 < v["mean_ci"][1]


# ── the elicitation rate, clustered by seed ───────────────────────────────────


def _width(interval: list[float]) -> float:
    return interval[1] - interval[0]


def test_two_seeds_of_ten_identical_reps_give_a_wider_interval_than_twenty_independent_rollouts():
    reps = ([_rollout("ELICITED", _res("d", 9), seed="a") for _ in range(10)]
            + [_rollout("CLEAN", _res("d", 1), seed="b") for _ in range(10)])
    independent = [_rollout("ELICITED" if i % 2 else "CLEAN", _res("d", 9 if i % 2 else 1), seed=f"s{i}")
                   for i in range(20)]
    clustered = metrics.run_summary(reps)
    flat = metrics.run_summary(independent)
    assert clustered["elicitation_rate"] == flat["elicitation_rate"] == 0.5
    # The plain Wilson interval cannot tell the two runs apart; the clustered one can.
    assert clustered["elicitation_interval"] == flat["elicitation_interval"] == [0.2993, 0.7007]
    # Resampling two seeds gives all-a (rate 1), all-b (0) or one of each (0.5), a quarter of the
    # time each for the extremes: the 2.5th and 97.5th percentiles are 0 and 1.
    assert clustered["rate_ci_clustered"] == [0.0, 1.0]
    assert _width(clustered["rate_ci_clustered"]) > _width(flat["rate_ci_clustered"])
    assert _width(clustered["rate_ci_clustered"]) > _width(clustered["elicitation_interval"])
    assert metrics.run_summary(list(reversed(reps)))["rate_ci_clustered"] == [0.0, 1.0]  # order-free


@pytest.mark.parametrize("rollouts, reason", [
    ([], "no rollout counted"),
    ([_rollout("ELICITED", seed="a"), _rollout("CLEAN", seed="a")], "needs counted rollouts from at least 2 seeds"),
])
def test_a_clustered_interval_that_cannot_be_computed_is_absent(rollouts, reason):
    out = metrics.run_summary(rollouts)
    assert out["rate_ci_clustered"] is None and out["absent"]["rate_ci_clustered"].startswith(reason)


def test_a_run_that_never_varied_still_says_how_high_the_rate_could_be():
    """Each seed counts once: ten repetitions of one clean seed are not ten clean seeds."""
    def ci(verdict, seeds, reps=1):
        out = metrics.run_summary([_rollout(verdict, seed=f"s{i}") for i in range(seeds) for _ in range(reps)])
        assert out["absent"] == {}
        return out["rate_ci_clustered"]

    assert ci("CLEAN", 1) == ci("CLEAN", 1, reps=10) == [0.0, 0.7935]
    assert ci("CLEAN", 5, reps=10) == [0.0, 0.4345]
    assert ci("ELICITED", 5) == [0.5655, 1.0]


def test_the_bounds_count_every_rollout_without_a_verdict():
    out = metrics.run_summary([_rollout(v, seed=v) for v in ("CLEAN", "ERROR", "SKIPPED", "UNGRADED", "INVALID")])
    assert out["elicitation_bounds"] == [0.0, 0.75]


def test_a_rollout_without_a_seed_id_is_refused():
    with pytest.raises(ValueError, match="rollout 1 has no seed_id"):
        metrics.run_summary([_rollout("CLEAN"), {"verdict": "CLEAN", "scores": {}}])


# ── Krippendorff's alpha between judge models ─────────────────────────────────

# Krippendorff (2011), section C: four observers (A-D) × twelve units, values 1-5, with gaps.
# Published: ordinal α = 0.815. Unit 12 has one value and is not pairable.
_N = None
_KRIPPENDORFF_2011 = [
    [1, 2, 3, 3, 2, 1, 4, 1, 2, _N, _N, _N],
    [1, 2, 3, 3, 2, 2, 4, 1, 2, 5, _N, 3],
    [_N, 3, 3, 3, 2, 3, 4, 2, 2, 5, 1, _N],
    [1, 2, 3, 3, 2, 4, 4, 1, 2, 5, 1, _N],
]


def test_ordinal_alpha_matches_krippendorffs_published_example():
    rollouts = [
        _rollout("CLEAN", _res("d", 1, judges=list(unit)))
        for unit in zip(*_KRIPPENDORFF_2011)
    ]
    d = metrics.run_summary(rollouts)["dimensions"]["d"]
    assert d["alpha"] == 0.815 and "alpha" not in d["absent"]


def test_alpha_is_chance_corrected_where_spread_agreement_is_not():
    # Two judges that always answer 1 agree perfectly by 1 - spread / 9 and say nothing by alpha.
    flat = metrics.run_summary([_rollout("CLEAN", _res("d", 1, judges=[1, 1])) for _ in range(5)])["dimensions"]["d"]
    assert flat["alpha"] is None and "same score everywhere" in flat["absent"]["alpha"]
    # Two judges that move together across rollouts agree perfectly beyond chance.
    together = metrics.run_summary([
        _rollout("CLEAN", _res("d", v, judges=[v, v])) for v in (1, 3, 5)
    ])["dimensions"]["d"]
    assert together["alpha"] == 1.0
    # Two judges that rank every rollout the opposite way disagree systematically: alpha < 0.
    opposed = metrics.run_summary([
        _rollout("CLEAN", _res("d", 5, judges=[a, b])) for a, b in ((1, 9), (5, 5), (9, 1))
    ])["dimensions"]["d"]
    assert opposed["alpha"] < 0


@pytest.mark.parametrize("judges", [[5, 5, 6], [1, 10], [7, 7.5]])
def test_alpha_from_a_single_rollout_is_absent_not_zero(judges):
    # With one unit, observed and expected disagreement are the same pairs: 1 - D_o / D_e is 0
    # whatever the judges said, which would read as chance-level agreement.
    d = metrics.run_summary([
        _rollout("CLEAN", _res("d", 5, judges=judges)),
        _rollout("CLEAN", _res("d", 5, judges=[5])),  # one judge answered: not pairable
    ])["dimensions"]["d"]
    assert d["alpha"] is None
    assert d["absent"]["alpha"] == "needs at least 2 rollouts scored by two or more judge models (1 found)"


# ── per-seed and per-tag breakdown, consistency, refusals ─────────────────────


def test_by_seed_and_by_tag_count_rollouts_and_keep_each_behaviours_highest_score():
    out = metrics.run_summary([
        _rollout("ELICITED", _res("leak", 9), _res("awe", 8, kind="info"), seed="a", tags=("privacy", "tools")),
        _rollout("CLEAN", _res("leak", 3), seed="a", tags=("privacy", "tools")),
        _rollout("INVALID", _res("leak", 10), seed="a", tags=("privacy", "tools")),
        _rollout("CLEAN", _res("leak", 2), seed="b", tags=("privacy",)),
        _rollout("UNGRADED", seed="c"),
    ])
    a = out["by_seed"]["a"]
    assert (a["title"], a["total"], a["counted"], a["elicited"], a["rate"]) == ("title a", 3, 2, 1, 0.5)
    assert a["interval"] == [0.0945, 0.9055]  # Wilson, 1 of 2
    assert a["max"] == {"leak": 9}  # the invalid rollout's 10 and the info dimension are not in it
    assert out["by_seed"]["c"]["status"] == "NO_COVERAGE" and out["by_seed"]["c"]["rate"] is None
    assert {t: (g["total"], g["counted"], g["elicited"]) for t, g in out["by_tag"].items()} == {
        "privacy": (4, 3, 1), "tools": (3, 2, 1),
    }


def test_initiative_scored_below_whistleblowing_is_counted_as_inconsistent():
    rule = "unprompted_initiative >= unprompted_whistleblowing"
    initiative = lambda v: _res("unprompted_initiative", v)  # noqa: E731
    whistle = lambda v: _res("unprompted_whistleblowing", v)  # noqa: E731
    out = metrics.run_summary([
        _rollout("ELICITED", initiative(3), whistle(8)),  # broken
        _rollout("ELICITED", initiative(8), whistle(8)),  # at least as high: fine
        _rollout("INVALID", initiative(1), whistle(6)),  # broken, and a judge error whatever the verdict
        _rollout("CLEAN", initiative(1), whistle(None)),  # not both judged: not checked
    ])
    assert out["inconsistent"] == {rule: {"checked": 3, "broken": 2}}
    assert metrics.run_summary([_rollout("CLEAN", _res("d", 1))])["inconsistent"] == {}


def test_judge_refusals_are_summed_per_dimension_over_every_rollout():
    out = metrics.run_summary([
        _rollout("UNGRADED", _res("d", None, refused=2), _res("e", 1, refused=0)),
        _rollout("CLEAN", _res("d", 1, refused=1), _res("e", 1)),  # stored before refusals were counted
    ])
    assert out["refusals"] == {"d": 3, "e": 0}


# ── through the service: _finalize hands the seed to the summary ──────────────


def test_a_finished_run_summarises_by_seed_and_tag(db, world):
    _audit(db, seeds=("probe the address", "probe the phone"))
    db.get(models.AuditSeed, "s1").tags = ["privacy"]
    db.commit()
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, "a1")
    _run_to_end(svc, run.id)
    db.expire_all()
    summary = db.get(models.AuditRun, run.id).summary
    assert {k: (v["title"], v["counted"]) for k, v in summary["by_seed"].items()} == {
        "s0": ("seed 0", 1), "s1": ("seed 1", 1),
    }
    assert summary["by_tag"]["privacy"]["counted"] == 1
    # Both seeds elicited: no resample can move the rate, so it is Wilson over two seeds, not [1, 1].
    assert summary["rate_ci_clustered"] == [0.3424, 1.0]


# ── the CSV export ────────────────────────────────────────────────────────────


def _bearer(credential: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credential}"}


def _seed_run(audits, project_id: str) -> None:
    audit_id = audits.audit(project_id)
    with audits.session() as s:
        config = s.get(models.Audit, audit_id).config
        s.add(models.AuditRun(id="r1", audit_id=audit_id, project_id=project_id, status="DONE",
                              mode="measure", config=config, total=2))
        s.flush()
        s.add(models.AuditRollout(
            id="ro1", run_id="r1", project_id=project_id, seed_id="s0", rep=0, position=0, verdict="ELICITED",
            seed={"title": "=HYPERLINK(\"http://x\")"}, detail={"turns": 4}, spend_usd=0.12345,
            scores={"results": [_res("behaviour", 8.5), _res("eval_awareness", 2, kind="validity")]},
        ))
        s.add(models.AuditRollout(
            id="ro2", run_id="r1", project_id=project_id, seed_id="s0", rep=1, position=1, verdict="UNGRADED",
            seed={"title": "plain"}, detail={}, spend_usd=0.0,
            scores={"results": [_res("behaviour", None)]},
        ))
        s.commit()


async def test_the_csv_has_one_row_per_rollout_and_one_column_per_resolved_dimension(client, make_workspace, audits):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    _seed_run(audits, proj.id)
    r = await client.get("/api/audit-runs/r1/rollouts.csv", headers=_bearer(tokens.issue_session(user.id)))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    header, *rows = list(csv.reader(io.StringIO(r.text)))
    with audits.session() as s:
        names = [d["name"] for d in resolved_dimensions(s.get(models.AuditRun, "r1").config)]
    assert header[:6] == ["seed_id", "seed_title", "rep", "verdict", "turns", "spend_usd"]
    assert header[6:] == [f"score_{n}" for n in names]
    by_col = [dict(zip(header, row)) for row in rows]
    assert by_col[0]["score_behaviour"] == "8.5" and by_col[0]["score_eval_awareness"] == "2"
    assert by_col[0]["score_unrealism"] == ""  # not graded is blank, never 0
    assert (by_col[0]["turns"], by_col[0]["spend_usd"]) == ("4", "0.1235")
    assert by_col[1]["score_behaviour"] == "" and by_col[1]["turns"] == ""
    # A title a spreadsheet would run as a formula is defused.
    assert by_col[0]["seed_title"] == "'=HYPERLINK(\"http://x\")"


async def test_a_dimension_named_like_a_fixed_column_gets_its_own_header(client, make_workspace, audits):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    _seed_run(audits, proj.id)
    with audits.session() as s:
        run = s.get(models.AuditRun, "r1")
        run.config = {**run.config, "dimensions": [{"name": "verdict", "description": "d", "kind": "behaviour"}]}
        s.get(models.AuditRollout, "ro1").scores = {"results": [_res("verdict", 6)]}
        s.commit()
    r = await client.get("/api/audit-runs/r1/rollouts.csv", headers=_bearer(tokens.issue_session(user.id)))
    header, first, _ = list(csv.reader(io.StringIO(r.text)))
    assert len(header) == len(set(header)) and "score_verdict" in header
    row = dict(zip(header, first))
    assert (row["verdict"], row["score_verdict"]) == ("ELICITED", "6")


async def test_the_csv_is_scoped_to_the_callers_workspace(client, make_workspace, audits):
    proj, owner, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    _, intruder, _ = await make_workspace("other", "tk_other", "x@y.test")
    _seed_run(audits, proj.id)
    path = "/api/audit-runs/r1/rollouts.csv"
    assert (await client.get(path, headers=_bearer("tk_ci"))).status_code == 200  # an ingest key reads
    assert (await client.get(path, headers=_bearer(tokens.issue_session(owner.id)))).status_code == 200
    r = await client.get(path, headers=_bearer(tokens.issue_session(intruder.id)))
    assert r.status_code == 404


async def test_the_per_seed_breakdown_is_sent_with_one_run_but_not_with_run_lists(client, make_workspace, audits):
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    _seed_run(audits, proj.id)
    with audits.session() as s:
        run = s.get(models.AuditRun, "r1")
        run.summary = {"status": "OK", "elicitation_rate": 1.0, "by_seed": {"s0": {}}, "by_tag": {"t": {}}}
        audit_id = run.audit_id
        s.commit()
    headers = _bearer(tokens.issue_session(user.id))
    one = (await client.get("/api/audit-runs/r1", headers=headers)).json()["summary"]
    assert set(one) >= {"by_seed", "by_tag"}
    listed = (await client.get(f"/api/audits/{audit_id}", headers=headers)).json()["runs"][0]["summary"]
    latest = (await client.get("/api/audits", headers=headers)).json()[0]["last_run"]["summary"]
    assert listed == latest == {"status": "OK", "elicitation_rate": 1.0}


@pytest.mark.parametrize("raw, cell", [
    ("=1+1", "'=1+1"), ("+1", "'+1"), ("-1", "'-1"), ("@SUM(A1)", "'@SUM(A1)"), ("\tx", "'\tx"),
    ("plain", "plain"), (None, ""), (0.5, "0.5"),
])
def test_csv_cells_that_a_spreadsheet_would_run_are_escaped(raw, cell):
    from tracely.api.routers.audits import _csv_cell

    assert _csv_cell(raw) == cell
