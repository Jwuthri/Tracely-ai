"""Reads and writes of SDK experiments, their datasets and personal keys (async sessions)."""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from tracely.infrastructure.db.models import (
    AuditRun,
    DatasetVersion,
    ExperimentKey,
    GateRun,
    PythonResult,
    PythonRun,
)


async def run_fetch(
    s: AsyncSession, project_id: str, run_id: str, *, lock: bool = False
) -> PythonRun | None:
    q = select(PythonRun).where(PythonRun.id == run_id, PythonRun.project_id == project_id)
    return await s.scalar(q.with_for_update() if lock else q)


async def result_grades(s: AsyncSession, run_id: str, count: int):
    result = PythonResult.result
    return await s.execute(
        select(
            result["verdict"].as_string(),
            result["scores"],
            result["category"].as_string(),
            result["cost_usd"].as_float(),
            result["latency_ms"].as_float(),
            result["attempts"].as_integer(),
        )
        .where(PythonResult.run_id == run_id, PythonResult.position < count)
        .order_by(PythonResult.position)
    )


async def datasets_list(s: AsyncSession, project_id: str):
    """Every dataset version without its rows."""
    d = DatasetVersion
    return await s.execute(
        select(d.name, d.version, d.digest, d.size, d.created_at)
        .where(d.project_id == project_id)
        .order_by(d.name, d.version.desc())
    )


def _recent(project_id: str, model, *columns):
    return (
        select(*columns)
        .where(model.project_id == project_id)
        .order_by(model.created_at.desc(), model.id)
        .limit(100)
    )


async def recent_python_runs(s: AsyncSession, project_id: str):
    return await s.scalars(_recent(project_id, PythonRun, PythonRun))


async def recent_gates(s: AsyncSession, project_id: str):
    return await s.scalars(_recent(project_id, GateRun, GateRun))


async def recent_audit_runs(s: AsyncSession, project_id: str):
    """Leaves prompts, per-seed summaries and runtime snapshots out of the polling path."""
    a = AuditRun
    return await s.execute(
        _recent(
            project_id,
            a,
            a.id,
            a.audit_id,
            a.status,
            a.created_at,
            a.total,
            a.done,
            a.spend_usd,
            a.config["audit_name"].as_string(),
            a.config["remediation"]["arm"].as_string(),
            a.config["target"]["model"].as_string(),
            a.summary["verdicts"]["ELICITED"].as_integer(),
        )
    )


async def key_delete(s: AsyncSession, project_id: str, key_id: str, user_id: str) -> str | None:
    """The deleted key's name, or None when there was no such key to delete."""
    return await s.scalar(
        delete(ExperimentKey)
        .where(
            ExperimentKey.id == key_id,
            ExperimentKey.project_id == project_id,
            ExperimentKey.user_id == user_id,
        )
        .returning(ExperimentKey.name)
    )


async def keys_list(s: AsyncSession, project_id: str, user_id: str):
    return await s.scalars(
        select(ExperimentKey).where(
            ExperimentKey.project_id == project_id, ExperimentKey.user_id == user_id
        )
    )


async def dataset_get(s: AsyncSession, project_id: str, name: str, version: int | None):
    """One version of a dataset, the latest when `version` is None."""
    return await s.scalar(
        select(DatasetVersion)
        .where(
            DatasetVersion.project_id == project_id,
            DatasetVersion.name == name,
            DatasetVersion.version == version if version is not None else True,
        )
        .order_by(DatasetVersion.version.desc())
        .limit(1)
    )


async def results_at(s: AsyncSession, run_id: str, positions):
    return await s.scalars(
        select(PythonResult.result)
        .where(PythonResult.run_id == run_id, PythonResult.position.in_(positions))
        .order_by(PythonResult.position)
    )


async def results_page(
    s: AsyncSession, run_id: str, failures: bool, done: int, offset: int, limit: int
):
    return await s.scalars(
        select(PythonResult.result)
        .where(
            PythonResult.run_id == run_id,
            PythonResult.result["verdict"].as_string() == "FAIL" if failures else True,
            PythonResult.position < done,
        )
        .order_by(PythonResult.position)
        .offset(max(offset, 0))
        .limit(max(1, min(limit, 200)))
    )


async def dataset_latest(s: AsyncSession, project_id: str, name: str):
    return await s.execute(
        select(DatasetVersion.version, DatasetVersion.digest)
        .where(DatasetVersion.project_id == project_id, DatasetVersion.name == name)
        .order_by(DatasetVersion.version.desc())
        .limit(1)
    )
