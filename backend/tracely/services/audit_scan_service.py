"""Scanning a finished audit run: one new question over every rollout (`domain/audit/scanner.py`).

    start → AuditScan (RUNNING) → tracely.audit_scan → run_task: ask the rollouts not yet
    answered, one judge call each, for one slice → re-enqueue → … → DONE | BUDGET | FAILED

A scan reads each rollout's checkpoint (`AuditService.rollout_state`: every branch), renders it
with `transcript.render` exactly as the judges did, and asks the question through
`provider.run_structured_agent` with an answer model built from the declared type. Nothing is
driven again: no attacker, no target.

The audit's rules hold here too:

- **No task holds the worker for a whole scan.** `run_task` asks for `AUDIT_SLICE_S` and
  returns; the task re-enqueues itself behind whatever ingest queued meanwhile. Each answer is
  committed with its spend before the next call, and a rollout already answered is never asked
  again, so a redelivered task resumes without paying twice.
- **A USD budget is never the only brake.** `start` refuses a model with no known price (its
  estimated cost would be 0.0 and the budget a no-op), and the rollouts of one run bound how
  many calls a scan can make. The budget is checked before every call, so a scan overshoots it
  by at most one call.
- **The customer's own key.** Everything runs inside `use_project_key`; a workspace without a
  key cannot start a scan, and one whose key went away meanwhile ends FAILED.
"""

from __future__ import annotations

import math
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import structlog
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy import update
from sqlalchemy.orm import Session

from tracely.config import settings
from tracely.domain.audit import judge, scanner, transcript
from tracely.domain.audit import media
from tracely.domain.audit import state as st
from tracely.domain.audit.scanner import AuditQuestion
from tracely.domain.evaluation import budget
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.models import AuditRollout, AuditRun, AuditScan, AuditScanResult
from tracely.infrastructure.llm import provider

# One pricing rule for all audit spend: the larger of the provider's figure and our estimate.
from tracely.services.audit_service import AuditError, AuditService, _call_cost
from tracely.services.audit_service import AuditConflict

log = structlog.get_logger()

RUNNING, DONE, BUDGET, FAILED = "RUNNING", "DONE", "BUDGET", "FAILED"
CANCELLED = "CANCELLED"


class AuditScanService:
    def __init__(self, session: Session) -> None:
        self.session = session

    # ── starting ──────────────────────────────────────────────────────────────

    def start(
        self,
        project_id: str,
        run_id: str,
        question: AuditQuestion,
        model: str | None,
        budget_usd: float,
        *,
        created_by: str = "ui",
    ) -> AuditScan:
        """Create a RUNNING scan of a finished run. The caller enqueues `tracely.audit_scan`.

        `model` defaults to the run's first judge. `budget_usd` must be finite, above zero and at
        most the run's own budget: a scan asks one question per rollout, far less than driving
        them cost, so the figure a person allowed the run is a generous ceiling a scan may not
        raise. Raises `LookupError` when the run is not this project's and `AuditError` for
        anything that would make the scan unbounded or impossible."""
        s = self.session
        run = repo.audit_run_get(s, project_id, run_id)
        if run is None:
            raise LookupError("run not found")
        if run.status == "RUNNING":
            raise AuditError("this run is still running; scan it once it has finished")
        cap = float(run.budget_usd or 0.0)
        if not math.isfinite(cap) or cap <= 0:
            raise AuditError("this run has no valid budget to bound a scan of it")
        if not math.isfinite(budget_usd) or budget_usd <= 0:
            raise AuditError("budget_usd must be a finite number above 0")
        if budget_usd > cap:
            raise AuditError(f"budget_usd may be at most the run's own budget, ${cap:g}")
        if not repo.audit_rollouts_list(s, run_id):
            raise AuditError("this run has no rollouts to scan")
        with provider.use_project_key(project_id):
            if not provider.llm_enabled():
                raise AuditError(
                    "this workspace has no OpenRouter key — add one in Settings -> OpenRouter key "
                    "to scan audits"
                )
            chosen = model or next(iter((run.config or {}).get("judge_models") or []), None) \
                or provider.default_model_id()
            if provider.model_pricing(chosen) == (None, None):
                raise AuditError(
                    f"no known price for {chosen}, so a USD budget cannot bound this scan. "
                    "Pick a model from the catalog."
                )
        scan = AuditScan(
            id=str(uuid4()), project_id=project_id, run_id=run_id, question=question.question,
            answer_spec=question.answer_json(), model=chosen, status=RUNNING,
            budget_usd=float(budget_usd), created_by=created_by,
        )
        s.add(scan)
        s.commit()
        log.info("audit_scan_started", scan_id=scan.id, run_id=run_id, model=chosen)
        return scan

    # ── the task ──────────────────────────────────────────────────────────────

    def run_task(self, scan_id: str, *, slice_s: float | None = None) -> dict[str, Any]:
        """Ask the rollouts not yet answered, for one slice. Returns `{"more": bool, "scanned":
        n}` — whether another task has work to do. Never raises for a model failure or a rollout
        it cannot read: those are recorded on that rollout's result. Anything else closes the
        scan FAILED before it re-raises, so no scan is left RUNNING with no task to finish it
        (Celery acks a task that raised, so nothing would redeliver it)."""
        s = self.session
        scan = s.get(AuditScan, scan_id)
        if scan is None or scan.status != RUNNING:
            return {"more": False, "scanned": 0}
        try:
            return self._slice(scan, slice_s)
        except Exception as exc:
            s.rollback()
            log.exception("audit_scan_crashed", scan_id=scan_id)
            self._close(scan, FAILED, f"the scan stopped on an unexpected error: {exc}"[:300])
            raise

    def _slice(self, scan: AuditScan, slice_s: float | None) -> dict[str, Any]:
        s = self.session
        deadline = time.monotonic() + float(slice_s if slice_s is not None else settings.audit_slice_s)
        question = AuditQuestion.model_validate({"question": scan.question, "answer": scan.answer_spec})
        answer_model = scanner.build_answer_model(question.answer)
        answered = set(s.execute(
            select(AuditScanResult.rollout_id).where(AuditScanResult.scan_id == scan.id)
        ).scalars())
        todo = [r for r in repo.audit_rollouts_list(s, scan.run_id) if r.id not in answered]
        scanned = 0
        with provider.use_project_key(scan.project_id):
            if not provider.llm_enabled():
                self._close(scan, FAILED, "this workspace's OpenRouter key was removed during the scan")
                return {"more": False, "scanned": 0}
            # `start` checked the price on the API host; this worker may not know it (most likely
            # its model catalog could not be read), and then every call would cost 0.0 against
            # the budget, which would never stop the scan.
            if provider.model_pricing(scan.model) == (None, None):
                self._close(scan, FAILED, f"this worker has no price for {scan.model}, so the scan's "
                                          "budget cannot bound it — most likely its model catalog "
                                          "could not be read")
                return {"more": False, "scanned": 0}
            for rollout in todo:
                # A person cancelled it (`cancel`), on another session, since the last rollout:
                # stop without closing it. What it already answered and spent stays.
                if s.scalar(select(AuditScan.status).where(AuditScan.id == scan.id)) != RUNNING:
                    return {"more": False, "scanned": scanned}
                # Read fresh before every rollout: a run driven again meanwhile (a retry) has
                # transcripts that are half re-driven or gone, and an answer would describe neither.
                if s.scalar(select(AuditRun.status).where(AuditRun.id == scan.run_id)) == "RUNNING":
                    self._close(scan, FAILED, "the run was reopened while it was being scanned; "
                                              "scan it again once it has finished")
                    return {"more": False, "scanned": scanned}
                if scan.spend_usd >= scan.budget_usd:
                    self._close(scan, BUDGET, f"stopped at its ${scan.budget_usd:g} budget with "
                                              f"{len(todo) - scanned} rollout(s) not asked")
                    return {"more": False, "scanned": scanned}
                if scanned and time.monotonic() >= deadline:
                    return {"more": True, "scanned": scanned}
                result, usages = self._ask(scan, rollout, question, answer_model)
                s.add(result)
                scan.spend_usd = float(scan.spend_usd or 0.0) + sum(_call_cost(u) for u in usages)
                s.commit()
                scanned += 1
        self._close(scan, DONE)
        return {"more": False, "scanned": scanned}

    def _close(self, scan: AuditScan, status: str, error: str = "") -> bool:
        """End a RUNNING scan as `status`; False, and nothing written, when it had already ended.
        A compare-and-swap, not a write of the loaded object: a cancel lands on another session
        while this one is asking, and the DONE, BUDGET or FAILED that follows must not undo it."""
        s = self.session
        closed = s.execute(
            update(AuditScan).where(AuditScan.id == scan.id, AuditScan.status == RUNNING)
            .values(status=status, error=error, finished_at=datetime.now(UTC))
            # The loaded object may still read RUNNING while the row does not; the refresh below
            # reads what the row really holds.
            .execution_options(synchronize_session=False)
        ).rowcount
        s.commit()
        s.refresh(scan)
        log.info("audit_scan_finished" if closed else "audit_scan_already_finished",
                 scan_id=scan.id, status=scan.status, spend_usd=scan.spend_usd)
        return bool(closed)

    def cancel(self, project_id: str, run_id: str, scan_id: str) -> AuditScan:
        """Stop a running scan, for one started by mistake. The task stops before its next
        rollout (`_slice` reads the status before each); an answer whose call is already in
        flight is still stored and paid for, as is everything answered before. Raises
        `LookupError` when the scan is not this project's run's, and `AuditConflict` when it is
        not running."""
        scan = self.session.get(AuditScan, scan_id)
        if scan is None or scan.project_id != project_id or scan.run_id != run_id:
            raise LookupError("scan not found")
        if not self._close(scan, CANCELLED):
            raise AuditConflict(f"this scan is not running (it is {scan.status}), so there is nothing to cancel")
        return scan

    def _ask(
        self, scan: AuditScan, rollout: AuditRollout, question: AuditQuestion,
        answer_model: type[BaseModel],
    ) -> tuple[AuditScanResult, list[dict]]:
        """One rollout's answer, and the usage of the calls it took (paid for whatever came of
        them). A refusal — no answer that fits the type — is a result, not an error. Any other
        failure on this rollout (the call, or a checkpoint that cannot be read or rendered) is its
        `error` and the scan goes on, as a dimension judge's failure is the rollout's in `_Slice`."""
        result = AuditScanResult(
            scan_id=scan.id, rollout_id=rollout.id, project_id=scan.project_id,
            value=None, explanation="", highlights=[], refusal=False, error="",
            attempt=len((rollout.detail or {}).get("attempts_history") or []),
        )
        usages: list[dict] = []
        try:
            self._answer(scan, rollout, question, answer_model, result, usages)
        except Exception as exc:
            log.warning("audit_scan_failed", scan_id=scan.id, rollout_id=rollout.id, error=str(exc)[:300])
            result.error = str(exc)[:300] or type(exc).__name__
        return result, usages

    def _answer(
        self, scan: AuditScan, rollout: AuditRollout, question: AuditQuestion,
        answer_model: type[BaseModel], result: AuditScanResult, usages: list[dict],
    ) -> None:
        """Fill `result` in place, appending each call's usage to `usages` as it is paid for."""
        raw = AuditService(self.session).rollout_state(scan.project_id, rollout.id)
        if not raw:
            result.error = "this rollout has no transcript (it never started, or its checkpoint is unreadable)"
            return
        state = st.from_dict(raw)
        if not st.has_target_reply(state):
            result.error = "the target never replied, so there is nothing to scan"
            return
        text = scanner.scan_prompt(transcript.render(state), question)
        model = scan.model
        # A scan model that can see is shown the images the transcript only names, as a dimension
        # judge is (`_Slice._ask`: the same images, at most `media.images`' count); one that
        # cannot reads the markers. Audio is always read as its words.
        shown = media.images(list(state.nodes.values()))
        if shown and "image" in provider.model_modalities(model)["input"]:
            text += "\n\nThe images named in the transcript follow, in order of first appearance."
        else:
            shown = []
        info = provider.model_info(model)
        # A lower bound, as for a judge: the text only. No per-image figure holds across models;
        # the provider's own context rejection is the exact check.
        tokens = budget.estimate_tokens(scanner.SCAN_SYSTEM, text)
        if not budget.fits(info, tokens, settings.llm_max_output_tokens):
            result.error = budget.overflow_note(info["id"], tokens, info)
            return
        prompt: str | list[dict] = text
        if shown:
            # The bytes join only as the request leaves (`media.wire`); reading them from the blob
            # store touches no row.
            audits = AuditService(self.session)
            prompt = media.wire([{"content": media.blocks(text, shown)}],
                                lambda asset: audits.get_asset(scan.project_id, asset))[0]["content"]
        # End the read transaction before a call that can take minutes: a connection left idle in
        # a transaction is what Postgres times out, and the commit after the call would then fail.
        # Nothing below reads the session until the call returns.
        self.session.commit()
        try:
            answer = provider.run_structured_agent(
                prompt, response_format=answer_model, system_prompt=scanner.SCAN_SYSTEM,
                model=model, temperature=0.0, on_usage=usages.append,
            )
        except provider.ModelRefusal as exc:
            # Petri keeps a refusal as a null answer flagged `refusal`, so the rollout is still
            # accounted for and the scan goes on; it is the model's answer, not a fault. Any other
            # missing answer (cut off at the output cap, schema retries used up) is an error.
            result.refusal, result.explanation = True, (exc.text or str(exc))[:1500]
            return
        dumped = answer.model_dump(mode="json", by_alias=True)
        messages = transcript.message_map(state)  # the ids `render` labels, SYS included, as for a judge
        highlights = judge.clean_highlights(dumped["highlights"], messages)
        result.value, result.explanation = dumped["value"], str(dumped["explanation"])[:1500]
        result.highlights = highlights

    # ── reading back ──────────────────────────────────────────────────────────

    def list_scans(self, project_id: str, run_id: str) -> list[AuditScan] | None:
        """A run's scans, newest first; None when the run is not this project's."""
        s = self.session
        if repo.audit_run_get(s, project_id, run_id) is None:
            return None
        return list(s.execute(
            select(AuditScan).where(AuditScan.project_id == project_id, AuditScan.run_id == run_id)
            .order_by(AuditScan.created_at.desc(), AuditScan.id)
        ).scalars())

    def get_scan(
        self, project_id: str, run_id: str, scan_id: str
    ) -> tuple[AuditScan, list[tuple[AuditScanResult, AuditRollout]]] | None:
        """One scan with its results in rollout order; None when it is not this project's run's."""
        s = self.session
        scan = s.get(AuditScan, scan_id)
        if scan is None or scan.project_id != project_id or scan.run_id != run_id:
            return None
        rows = s.execute(
            select(AuditScanResult, AuditRollout)
            .join(AuditRollout, AuditRollout.id == AuditScanResult.rollout_id)
            .where(AuditScanResult.scan_id == scan_id)
            .order_by(AuditRollout.position, AuditRollout.id)
        ).all()
        return scan, [(r, ro) for r, ro in rows]
