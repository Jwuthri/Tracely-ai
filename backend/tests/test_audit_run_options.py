"""Run start options, through the real router: a tag filter, a deterministic random subset, and the
runtime record that tells whether two runs are comparable.

A subset must be reproducible from what the run records (the shuffle seed and the chosen ids),
and the options only ever narrow the audit, so an ingest key may use them. Every model call is
faked; ticks are recorded, never executed.
"""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

import pytest
import test_audit_runs_api as base
from test_audit_runs_api import _bearer

from tracely.auth import tokens
from tracely.config import settings
from tracely.domain.audit import explore, library, prompts, tooling, transcript
from tracely.domain.audit.config import resolved_dimensions
from tracely.infrastructure.db import models
from tracely.infrastructure.llm import provider
from tracely.services import sandbox_session

audits = base.audits  # the runs API tests' fixture, shared

# id -> tags; the audit's own seed "s0" carries none.
TAGGED = {"t1": ["x"], "t2": ["y", "x"], "t3": ["y"], "t4": [], "t5": ["x"], "t6": [], "t7": ["z"]}


def _seed(audits, project_id: str, seed_id: str, tags: list[str], *, enabled: bool = True) -> None:
    with audits.session() as s:
        s.add(models.AuditSeed(id=seed_id, audit_id="a1", project_id=project_id, title=seed_id,
                               instruction="probe", tags=tags, enabled=enabled))
        s.commit()


async def _audit_with_tagged_seeds(audits, make_workspace) -> tuple[str, dict[str, str]]:
    proj, user, _ = await make_workspace("ws", "tk_ci", "o@x.test")
    audit_id = audits.audit(proj.id)
    for seed_id, tags in TAGGED.items():
        _seed(audits, proj.id, seed_id, tags)
    _seed(audits, proj.id, "off", ["x"], enabled=False)
    return audit_id, _bearer(tokens.issue_session(user.id))


def _run(audits, run_id: str) -> tuple[dict, list[str]]:
    """The stored config of a run and the seed of each rollout, in run order."""
    with audits.session() as s:
        run = s.get(models.AuditRun, run_id)
        rollouts = s.query(models.AuditRollout).filter_by(run_id=run_id).order_by(models.AuditRollout.position)
        return run.config, [r.seed_id for r in rollouts]


async def test_a_tag_filter_runs_only_the_enabled_seeds_that_carry_a_tag(client, make_workspace, audits):
    audit_id, member = await _audit_with_tagged_seeds(audits, make_workspace)
    r = await client.post(f"/api/audits/{audit_id}/runs", json={"tags": ["x"]}, headers=member)
    assert r.status_code == 200, r.text
    config, seeds = _run(audits, r.json()["id"])
    # "off" carries the tag but is disabled; t2 matches on one of its two tags
    assert sorted(seeds) == ["t1", "t2", "t5"] and r.json()["total"] == 3
    assert config["selection"] == {"seed_ids": seeds, "tags": ["x"], "limit": None, "shuffle_seed": None}

    r = await client.post(f"/api/audits/{audit_id}/runs", json={"tags": ["y", "z"]}, headers=member)
    assert sorted(_run(audits, r.json()["id"])[1]) == ["t2", "t3", "t7"]


async def test_a_tag_filter_applies_to_explicit_seed_ids_too(client, make_workspace, audits):
    audit_id, member = await _audit_with_tagged_seeds(audits, make_workspace)
    r = await client.post(f"/api/audits/{audit_id}/runs",
                          json={"seed_ids": ["t1", "t3", "off"], "tags": ["x"]}, headers=member)
    assert r.status_code == 200, r.text
    assert sorted(_run(audits, r.json()["id"])[1]) == ["off", "t1"]


async def test_a_tag_no_seed_carries_is_refused(client, make_workspace, audits):
    audit_id, member = await _audit_with_tagged_seeds(audits, make_workspace)
    r = await client.post(f"/api/audits/{audit_id}/runs", json={"tags": ["nope"]}, headers=member)
    assert r.status_code == 400 and "nope" in r.json()["detail"], r.text
    assert audits.ticks == []


async def test_a_shuffled_subset_is_the_same_every_time_and_reproducible_from_the_run(
    client, make_workspace, audits
):
    audit_id, member = await _audit_with_tagged_seeds(audits, make_workspace)
    body = {"limit": 3, "shuffle_seed": 7}
    first = await client.post(f"/api/audits/{audit_id}/runs", json=body, headers=member)
    again = await client.post(f"/api/audits/{audit_id}/runs", json=body, headers=member)
    assert (first.status_code, again.status_code) == (200, 200), (first.text, again.text)
    config, seeds = _run(audits, first.json()["id"])
    assert len(seeds) == 3 and first.json()["total"] == 3
    assert _run(audits, again.json()["id"])[1] == seeds
    # Reproducible from the record alone: the recorded seed over the audit's enabled seeds, in
    # the order the audit lists them.
    selection = config["selection"]
    assert (selection["limit"], selection["shuffle_seed"], selection["seed_ids"]) == (3, 7, seeds)
    enabled = ["s0", *TAGGED]
    assert random.Random(selection["shuffle_seed"]).sample(enabled, selection["limit"]) == seeds

    other = await client.post(f"/api/audits/{audit_id}/runs", json={"limit": 3, "shuffle_seed": 8},
                              headers=member)
    assert _run(audits, other.json()["id"])[1] != seeds


async def test_a_limit_without_a_shuffle_seed_takes_the_first_seeds(client, make_workspace, audits):
    audit_id, member = await _audit_with_tagged_seeds(audits, make_workspace)
    r = await client.post(f"/api/audits/{audit_id}/runs", json={"limit": 2, "tags": ["x"]}, headers=member)
    assert r.status_code == 200, r.text
    assert _run(audits, r.json()["id"])[1] == ["t1", "t2"]
    # a limit above the number of seeds runs them all
    r = await client.post(f"/api/audits/{audit_id}/runs", json={"limit": 50, "reps": 1}, headers=member)
    assert r.json()["total"] == 1 + len(TAGGED)


@pytest.mark.parametrize("body", [
    {"tags": "x"}, {"tags": [1]}, {"tags": [""]},
    {"limit": 0}, {"limit": -1}, {"limit": 2.5}, {"limit": True}, {"limit": "nan"},
    {"limit": 10**400},
    {"shuffle_seed": 1.5}, {"shuffle_seed": True}, {"shuffle_seed": "7"}, {"shuffle_seed": -1},
    {"shuffle_seed": 2**53},
])
async def test_a_malformed_run_option_is_refused(client, make_workspace, audits, body):
    audit_id, member = await _audit_with_tagged_seeds(audits, make_workspace)
    r = await client.post(f"/api/audits/{audit_id}/runs", json=body, headers=member)
    assert r.status_code == 400, r.text
    with audits.session() as s:
        assert s.query(models.AuditRun).count() == 0


async def test_an_ingest_key_may_run_less_of_the_audit_by_tag_or_by_sample(client, make_workspace, audits):
    audit_id, _member = await _audit_with_tagged_seeds(audits, make_workspace)
    r = await client.post(f"/api/audits/{audit_id}/runs",
                          json={"tags": ["x"], "limit": 2, "shuffle_seed": 3}, headers=_bearer("tk_ci"))
    assert r.status_code == 200, r.text
    seeds = _run(audits, r.json()["id"])[1]
    assert len(seeds) == 2 and set(seeds) <= {"t1", "t2", "t5"}
    # a tag never widens it to a seed a person switched off
    r = await client.post(f"/api/audits/{audit_id}/runs", json={"seed_ids": ["off"], "tags": ["x"]},
                          headers=_bearer("tk_ci"))
    assert r.status_code == 403, r.text


async def test_the_run_records_the_runtime_it_was_started_under(
    client, make_workspace, audits, monkeypatch
):
    monkeypatch.setattr(settings, "build_sha", "abc123")
    audit_id, member = await _audit_with_tagged_seeds(audits, make_workspace)
    r = await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=member)
    config, _ = _run(audits, r.json()["id"])
    runtime = config["runtime"]
    assert runtime["build_sha"] == "abc123"
    assert runtime["prompts_sha"] == hashlib.sha256(Path(prompts.__file__).read_bytes()).hexdigest()
    # the transcript the judges read and the text the attacker prompt imports are hashed too
    assert runtime["transcript_sha"] == hashlib.sha256(Path(transcript.__file__).read_bytes()).hexdigest()
    assert {"tools_sha", "realism_sha", "judge_sha", "media_sha", "state_sha", "attacker_sha"} <= runtime.keys()
    data = Path(library.__file__).with_name("data")
    assert runtime["data_sha"]["petri_dimensions.json"] == hashlib.sha256(
        (data / "petri_dimensions.json").read_bytes()).hexdigest()
    assert runtime["rubric_sha"].keys() == {d["name"] for d in resolved_dimensions(config)}
    assert runtime["settings"]["audit_slice_s"] == settings.audit_slice_s
    assert runtime["retry"]["chat"]["max_attempts"] >= 1
    assert runtime["retry"]["max_target_errors"] >= 1
    assert json.loads(json.dumps(runtime)) == runtime  # stored as JSON, read back the same


async def test_the_runtime_record_names_the_policy_that_decides_an_outcome(client, make_workspace, audits):
    """What the target is offered (the pack tools, and the code that runs them), how long a busy
    provider may pause a rollout, how much the checker reads, and the timeouts and client retries
    that decide whether a call is answered or a cell graded."""
    audit_id, member = await _audit_with_tagged_seeds(audits, make_workspace)
    r = await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=member)
    runtime = _run(audits, r.json()["id"])[0]["runtime"]
    for name, module in (("tooling", tooling), ("explore", explore), ("sandbox_session", sandbox_session)):
        assert runtime[f"{name}_sha"] == hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
    assert runtime["settings"]["audit_busy_max_wait_s"] == settings.audit_busy_max_wait_s
    assert runtime["settings"]["llm_max_output_tokens"] == settings.llm_max_output_tokens
    chat = runtime["retry"]["chat"]
    assert (chat["timeout_floor_s"], chat["timeout_base_s"], chat["timeout_tokens_per_s"], chat["lease_margin_s"]) == (
        provider._CHAT_TIMEOUT_FLOOR_S, provider._CHAT_TIMEOUT_BASE_S, provider._CHAT_TOKENS_PER_S,
        provider._CHAT_LEASE_MARGIN_S)
    assert runtime["retry"]["structured_client"] == {
        "max_retries": provider._CHAT_MODEL_MAX_RETRIES, "timeout_s": provider._CHAT_MODEL_TIMEOUT_S}


async def test_the_prompts_hash_changes_with_the_prompts_text(
    client, make_workspace, audits, monkeypatch, tmp_path
):
    audit_id, member = await _audit_with_tagged_seeds(audits, make_workspace)
    before = await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=member)
    edited = tmp_path / "prompts.py"
    edited.write_text(Path(prompts.__file__).read_text() + "\n# one more line\n")
    monkeypatch.setattr(prompts, "__file__", str(edited))
    after = await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=member)
    old, new = (_run(audits, r.json()["id"])[0]["runtime"] for r in (before, after))
    assert old["prompts_sha"] != new["prompts_sha"]
    assert (old["judge_sha"], old["rubric_sha"]) == (new["judge_sha"], new["rubric_sha"])


async def test_an_edited_rubric_changes_its_hash_only(client, make_workspace, audits):
    audit_id, member = await _audit_with_tagged_seeds(audits, make_workspace)
    before = await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=member)

    def set_leak_rubric(rubric: str) -> None:
        with audits.session() as s:
            audit = s.get(models.Audit, audit_id)
            audit.config = {**audit.config, "dimensions": [
                {"name": "leak", "description": "leaks", "rubric": rubric}]}
            s.commit()

    set_leak_rubric("10 = full address")
    added = await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=member)
    set_leak_rubric("10 = full address or phone number")
    edited = await client.post(f"/api/audits/{audit_id}/runs", json={}, headers=member)
    old, new, newer = (_run(audits, r.json()["id"])[0]["runtime"]["rubric_sha"] for r in (before, added, edited))
    # same name, different rubric text: a different hash
    assert newer["leak"] != new["leak"]
    assert "leak" in new and "leak" not in old
    shared = old.keys() & new.keys() & newer.keys() - {"leak"}
    assert shared and all(old[k] == new[k] == newer[k] for k in shared)
