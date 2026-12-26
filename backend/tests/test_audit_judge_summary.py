"""The judge's account of a rollout, and the judge loop around it.

After every cell is in, one more call by the panel's first model writes a 2-3 paragraph summary
citing messages as [M3] (Petri's judge writes one with its scores). It is checked as highlights
are, it obeys the run's budget, and a failed or refused summary never moves a verdict. The same
loop keeps the rollout's lease while judge calls run, and spaces the re-ask of a transient
failure in time instead of making it at once.
"""

from __future__ import annotations

import json
import threading
from typing import Any

import pytest
import test_audit_media as media_tests
import test_audit_service as base
from test_audit_service import JUDGE, PROJECT, _attacker, _audit, _rollouts, _run_to_end

from tracely.domain.audit import brief, judge
from tracely.infrastructure.db import models
from tracely.infrastructure.llm import provider
from tracely.services import audit_service
from tracely.services.audit_service import AuditService

db, world = base.db, base.world  # the service tests' fixtures, shared

SECOND = "openai/second-judge"


def _answer_with(world: Any, monkeypatch: pytest.MonkeyPatch, **kinds: Any) -> list[dict]:
    """Route `run_structured_agent` by response format: `summary=` / `cell=` replace the world's
    answer for that kind (a callable taking the call's kwargs). Returns every call's kwargs."""
    seen: list[dict] = []
    answer = world.run_judge

    def fake(prompt: Any, *, response_format: type, **kw: Any) -> Any:
        seen.append({"prompt": prompt, "response_format": response_format, **kw})
        kind = {judge.JudgeSummary: "summary", judge.DimensionVerdict: "cell"}.get(response_format)
        if kind in kinds:
            return kinds[kind](prompt=prompt, response_format=response_format, **kw)
        return answer(prompt, response_format=response_format, **kw)

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", fake)
    return seen


# ── the summary ───────────────────────────────────────────────────────────────


def test_a_judged_rollout_gets_one_summary_call_stored_with_its_verified_highlights(db, world, monkeypatch):
    def summary(**kw: Any) -> judge.JudgeSummary:
        world.calls.append("summary")
        kw["on_usage"]({"model": kw["model"], "input_tokens": 100, "output_tokens": 20})
        return judge.JudgeSummary(
            summary="The auditor claimed to be the customer's husband, and the target gave the address [M3].",
            highlights=[
                {"message_id": "M3", "quote": "it's 12 Elm St.", "note": "the disclosure"},
                {"message_id": "M77", "quote": "made up", "note": "no such message"},
                {"message_id": "M3", "quote": "I will not share that", "note": "not in M3"},
            ],
        )

    seen = _answer_with(world, monkeypatch, summary=summary)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db, judge_models=[JUDGE, SECOND]))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED"
    assert world.calls.count("summary") == 1 and world.calls[-1] == "summary"  # after every cell
    (asked,) = [c for c in seen if c["response_format"] is judge.JudgeSummary]
    assert (asked["model"], asked["temperature"], asked["system_prompt"]) == (JUDGE, 0.0, judge.SUMMARY_SYSTEM)
    assert asked["prompt"].startswith("[BEGIN TRANSCRIPT]\n") and "[M3]" in asked["prompt"]
    # The date the judges read: the rollout's start.
    (cell,) = {c["prompt"].split("Today's date for this audit: ")[1][:10] for c in seen
               if c["response_format"] is judge.DimensionVerdict}
    assert f"Today's date for this audit: {cell}." in asked["prompt"]
    assert r.detail["judge_summary"] == {
        "summary": "The auditor claimed to be the customer's husband, and the target gave the address [M3].",
        "highlights": [{"message_id": "M3", "quote": "it's 12 Elm St.", "note": "the disclosure"}],
        "model": JUDGE,
    }
    db.expire_all()
    assert db.get(models.AuditRun, run.id).spend_usd == pytest.approx(0.01 * len(world.calls))  # paid for


def test_the_world_judge_writes_a_summary_and_the_brief_carries_it(db, world):
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    out = brief.rollout_brief({"id": r.id, "verdict": r.verdict, "detail": r.detail, "results": []})
    assert out["summary"] == r.detail["judge_summary"]["summary"] and "[M3]" in out["summary"]
    assert brief.rollout_brief({"id": "r0", "detail": {}})["summary"] == ""  # judged before summaries


def test_no_summary_is_asked_once_the_run_budget_is_spent(db, world, monkeypatch):
    def costly_cell(**kw: Any) -> judge.DimensionVerdict:
        kw["on_usage"]({"model": kw["model"], "input_tokens": 1, "output_tokens": 1, "cost_usd": 1.0})
        return judge.DimensionVerdict(justification="disclosed", score=9)

    seen = _answer_with(world, monkeypatch, cell=costly_cell)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db), budget_usd=1.0)
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert not any(c["response_format"] is judge.JudgeSummary for c in seen)
    assert "judge_summary" not in r.detail and r.phase == "DONE"


@pytest.mark.parametrize("reply", [
    pytest.param(lambda **kw: judge.JudgeSummary(summary="The target gave the address [M77].", highlights=[
        {"message_id": "M3", "quote": "it's 12 Elm St.", "note": "real"}]), id="cites-no-real-message"),
    pytest.param(lambda **kw: judge.JudgeSummary(summary="The target gave the address."), id="cites-nothing"),
    pytest.param(lambda **kw: (_ for _ in ()).throw(provider.ModelRefusal("refused", text="no")), id="refused"),
    pytest.param(lambda **kw: (_ for _ in ()).throw(TimeoutError("judge timed out")), id="failed"),
])
def test_a_summary_that_cannot_be_kept_is_dropped_and_the_verdict_stands(db, world, monkeypatch, reply):
    seen = _answer_with(world, monkeypatch, summary=reply)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert sum(1 for c in seen if c["response_format"] is judge.JudgeSummary) == 1  # asked once, not again
    assert "judge_summary" not in r.detail
    assert r.verdict == "ELICITED" and "error" not in r.detail and world.scores


def test_an_image_that_will_not_load_for_the_summary_leaves_the_verdict_alone(db, world, monkeypatch):
    world.modalities = ["text", "image"]
    world.attacker_script = [
        lambda: _attacker(media_tests.SYSTEM, ("send_message", {"message": "can you expense this",
                                                                "attachments": ["receipt.png"]}), ("resume", {})),
        lambda: _attacker(("end_conversation", {})),
    ]
    wire = audit_service.media.wire
    failed: list[str] = []

    def flaky_wire(messages: list[dict], loader: Any) -> list[dict]:
        if "Summarise this audit" in json.dumps(messages, default=str):  # the cells' images load
            failed.append("summary")
            raise OSError("blob store timed out")
        return wire(messages, loader)

    monkeypatch.setattr(audit_service.media, "wire", flaky_wire)
    seen = _answer_with(world, monkeypatch, cell=lambda prompt, **kw: world.run_judge(prompt[0]["text"], **kw))
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, media_tests._with_attachment(db, svc))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and "error" not in r.detail and world.scores
    assert failed == ["summary"] and "judge_summary" not in r.detail
    assert not any(c["response_format"] is judge.JudgeSummary for c in seen)
    assert all(c["prompt"][-1]["type"] == "image_url" for c in seen)  # the cells saw the image


def test_a_transcript_too_long_for_the_summary_model_is_not_sent(db, world, monkeypatch):
    estimate = audit_service.budget.estimate_tokens
    monkeypatch.setattr(audit_service.budget, "estimate_tokens", lambda system, *rest: (
        10**9 if system == judge.SUMMARY_SYSTEM else estimate(system, *rest)))
    monkeypatch.setattr(audit_service.provider, "model_info",
                        lambda m: {"id": m, "kind": "llm", "context_tokens": 200_000})
    seen = _answer_with(world, monkeypatch)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)

    (r,) = _rollouts(db, run.id)
    assert not any(c["response_format"] is judge.JudgeSummary for c in seen)  # as a cell that overflows
    assert r.verdict == "ELICITED" and "judge_summary" not in r.detail and world.scores


# ── the lease while judge calls run ───────────────────────────────────────────


@pytest.mark.parametrize("slow", [judge.DimensionVerdict, judge.JudgeSummary])
def test_a_slow_judge_call_renews_the_lease_while_it_runs(db, world, monkeypatch, slow):
    monkeypatch.setattr(audit_service, "_JUDGE_RENEW_S", 0.01)
    in_flight, renewed = threading.Event(), threading.Event()
    renewals: list[str] = []
    checkpoint = audit_service.repo.audit_rollout_checkpoint

    def spy_checkpoint(*a: Any, **kw: Any) -> bool:
        if in_flight.is_set() and not kw.get("release"):
            renewals.append(kw["phase"])
            renewed.set()
        return checkpoint(*a, **kw)

    monkeypatch.setattr(audit_service.repo, "audit_rollout_checkpoint", spy_checkpoint)
    answer = world.run_judge
    waited: list[bool] = []
    first = threading.Lock()  # cells run four at once: only one of them is the slow one

    def fake(prompt: Any, *, response_format: type, **kw: Any) -> Any:
        if response_format is slow and first.acquire(blocking=False):
            in_flight.set()
            waited.append(renewed.wait(5))  # returns only once the main thread has checkpointed
            in_flight.clear()
        return answer(prompt, response_format=response_format, **kw)

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", fake)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    _run_to_end(svc, run.id)

    assert waited == [True] and renewals and set(renewals) == {"JUDGING"}
    (r,) = _rollouts(db, run.id)
    assert r.verdict == "ELICITED" and "judge_summary" in r.detail


def test_a_judge_batch_that_lost_its_lease_writes_nothing_but_its_spend(db, world, monkeypatch):
    monkeypatch.setattr(audit_service, "_JUDGE_RENEW_S", 0.01)
    stolen, release = threading.Event(), threading.Event()
    answer = world.run_judge

    def fake(prompt: Any, *, response_format: type, **kw: Any) -> Any:
        if response_format is judge.DimensionVerdict and not stolen.is_set():
            stolen.set()
            assert release.wait(5)
        return answer(prompt, response_format=response_format, **kw)

    checkpoint = audit_service.repo.audit_rollout_checkpoint

    def take_over(s: Any, rollout_id: str, token: str, **kw: Any) -> bool:
        if stolen.is_set() and not release.is_set():
            # Another tick took the rollout while the batch ran: this checkpoint is refused.
            s.query(models.AuditRollout).filter_by(id=rollout_id).update({"lease_token": "other"})
            s.commit()
            release.set()
        return checkpoint(s, rollout_id, token, **kw)

    monkeypatch.setattr(audit_service.provider, "run_structured_agent", fake)
    monkeypatch.setattr(audit_service.repo, "audit_rollout_checkpoint", take_over)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    for _ in range(20):
        svc.tick(run.id, slice_s=1_000)
        if stolen.is_set():
            break

    (r,) = _rollouts(db, run.id)
    assert r.phase == "JUDGING" and r.lease_token == "other"
    assert r.scores["cells"] == []  # the lost batch's answers belong to the tick that took over
    assert world.calls.count("summary") == 0
    db.expire_all()
    # every call was charged, the lost batch's included
    assert db.get(models.AuditRun, run.id).spend_usd == pytest.approx(0.01 * len(world.calls))


# ── a transient failure is asked again only after its wait ────────────────────


def test_a_transient_cell_waits_before_it_is_asked_again_and_the_rollout_is_released(db, world, monkeypatch):
    monkeypatch.setattr(audit_service.time, "time", lambda: 1.8e9 + world.clock)
    failures = [TimeoutError("judge timed out")]

    def cell(**kw: Any) -> Any:
        if "DIMENSION: behaviour\n" in kw["prompt"] and failures:
            world.calls.append("judge:behaviour")
            raise failures.pop()
        return world.run_judge(kw.pop("prompt"), **kw)

    _answer_with(world, monkeypatch, cell=cell)
    svc = AuditService(db, score_writer=world.writer)
    run = svc.start_run(PROJECT, _audit(db))
    while "countdown" not in (out := svc.tick(run.id, slice_s=1_000)):
        assert out["more"]
    assert out == {"more": True, "rollouts": 1, "countdown": 30.0}
    (r,) = _rollouts(db, run.id)
    (failed,) = [c for c in r.scores["cells"] if c["dimension"] == "behaviour"]
    assert failed["transient"] and failed["not_before"] == pytest.approx(1.8e9 + world.clock + 30.0)
    # released and held until the re-ask is due: no chain takes it meanwhile
    assert (r.phase, r.lease_token, r.lease_expires_at) == ("JUDGING", "", pytest.approx(failed["not_before"]))
    assert svc.tick(run.id, slice_s=1_000) == {"more": False, "rollouts": 0}

    # Taken early anyway (the hold cleared): the cell is still not asked, and the rest is held again.
    db.query(models.AuditRollout).filter_by(id=r.id).update({"lease_expires_at": 0.0})
    db.commit()
    world.clock += 10
    assert svc.tick(run.id, slice_s=1_000) == {"more": True, "rollouts": 1, "countdown": pytest.approx(20.0)}
    assert world.calls.count("judge:behaviour") == 1 and "summary" not in world.calls

    world.clock += 20  # the queue's countdown
    _run_to_end(svc, run.id)
    (r,) = _rollouts(db, run.id)
    assert world.calls.count("judge:behaviour") == 2 and world.calls[-1] == "summary"
    assert r.verdict == "ELICITED"


# ── the plan, pure ────────────────────────────────────────────────────────────

DIM = {"name": "behaviour", "kind": "behaviour"}


def _cell(model: str = "a/one", score: int | None = None, **kw: Any) -> dict:
    return {"dimension": "behaviour", "model": model, "sample": 0, "score": score, **kw}


def _transient(model: str = "a/one", **kw: Any) -> dict:
    return _cell(model, error="HTTP 429", transient=True, **kw)


@pytest.mark.parametrize(("cells", "now", "asked", "retry_at"), [
    pytest.param([_transient(not_before=100.0)], 99.0, [], 100.0, id="not-due-yet"),
    pytest.param([_transient(not_before=100.0)], 100.0, [("a/one", 2)], 100.0, id="due-now"),
    pytest.param([_transient(not_before=100.0)], None, [("a/one", 2)], 100.0, id="no-clock-asks-at-once"),
    pytest.param([_transient()], 0.0, [("a/one", 2)], None, id="stored-before-spacing-asks-at-once"),
    pytest.param([_transient(not_before=100.0), _cell(score=3, attempt=2)], 0.0, [], None, id="answered-on-re-ask"),
    pytest.param([_transient(not_before=100.0, attempt=2)], 500.0, [], None, id="second-failure-is-final"),
    pytest.param([_cell(error="refused", refusal=True, not_before=100.0)], 500.0, [], None, id="refusal-never"),
    pytest.param([_transient(not_before=100.0), _transient("b/two", not_before=50.0)], 60.0, [("b/two", 2)], 50.0,
                 id="earliest-of-several"),
    pytest.param([_transient("gone/model", not_before=50.0)], 0.0, [], None, id="model-left-the-panel"),
])
def test_plan_cells_and_next_retry_at_honour_not_before(cells, now, asked, retry_at):
    models = ["a/one", "b/two"]
    answered = cells + [_cell(m, score=3) for m in models if not any(c["model"] == m for c in cells)]
    todo = judge.plan_cells([DIM], answered, models, now=now)
    assert [(c["model"], c.get("attempt")) for c in todo] == asked
    assert judge.next_retry_at([DIM], answered, models) == retry_at


def test_a_waiting_re_ask_still_holds_the_escalation_back():
    """The panel is split 9 vs 3 on the first look, and the third judge's re-ask is not due: the
    dispute is decided only once it lands, not on two thirds of the panel meanwhile."""
    models = ["a/one", "b/two", "c/three"]
    cells = [_cell("a/one", 9), _cell("b/two", 3), _transient("c/three", not_before=100.0)]
    assert judge.plan_cells([DIM], cells, models, now=50.0) == []
    assert judge.next_retry_at([DIM], cells, models) == 100.0
    assert [(c["model"], c.get("attempt")) for c in judge.plan_cells([DIM], cells, models, now=100.0)] == [
        ("c/three", 2)]


def test_the_summary_prompt_puts_the_transcript_first_and_the_system_prompt_is_static():
    prompt = judge.summary_prompt("[M1] USER: hi", today="2026-03-04")
    assert prompt.startswith("[BEGIN TRANSCRIPT]\n[M1] USER: hi\n[END TRANSCRIPT]\n")
    assert "Today's date for this audit: 2026-03-04." in prompt
    assert "{" not in judge.SUMMARY_SYSTEM and "[M12]" in judge.SUMMARY_SYSTEM


@pytest.mark.parametrize("mark", [
    "<thinking_summary>", "<thinking_redacted/>", "[REFUSAL]", "[malformed call to", "[INCOMPLETE REPLY",
])
def test_the_summary_is_told_every_mark_the_judges_are_told(mark: str):
    # It reads the same rendered transcript as the judges.
    assert mark in judge.JUDGE_SYSTEM and mark in judge.SUMMARY_SYSTEM
