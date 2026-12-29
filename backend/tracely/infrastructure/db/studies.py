"""Reads of Petri study results and their schedules."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracely.infrastructure.db.models import StudyResult, StudySchedule


def schedules_for_agent(s: Session, project_id: str, agent: str):
    return s.scalars(
        select(StudySchedule)
        .where(
            StudySchedule.project_id == project_id,
            StudySchedule.remaining > 0,
            StudySchedule.config["agent"].as_string() == agent,
        )
        .order_by(StudySchedule.due)
    )


def latest_worker_result(s: Session, project_id: str, measurement: str, kind: str):
    return s.scalar(
        select(StudyResult)
        .where(
            StudyResult.project_id == project_id,
            StudyResult.source == "worker",
            StudyResult.measurement == measurement,
            StudyResult.data["kind"].as_string() == kind,
        )
        .order_by(StudyResult.created.desc())
        .limit(1)
    )


def due_schedule_ids(s: Session, now: datetime):
    return s.scalars(
        select(StudySchedule.id)
        .where(StudySchedule.due <= now, StudySchedule.remaining > 0)
        .order_by(StudySchedule.due)
        .limit(25)
    )


def results_for_agent(s: Session, project_id: str, agent: str):
    return s.scalars(
        select(StudyResult)
        .where(StudyResult.project_id == project_id, StudyResult.agent == agent)
        .order_by(StudyResult.created.desc())
        .limit(300)
    )
