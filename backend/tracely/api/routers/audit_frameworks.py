"""Which OWASP, NIST and MITRE categories an agent's audits tested. Coverage, not compliance."""

import csv
import io

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from tracely.api.auth import get_project_id
from tracely.api.routers.audits import _csv_cell
from tracely.infrastructure.db import repositories as repo
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.services import audit_frameworks

router = APIRouter(prefix="/api")


@router.get("/audit-frameworks")
def frameworks(
    agent: str = Query("", max_length=128),
    audit_id: str = Query("", max_length=36),
    format: str = Query("json", pattern="^(json|csv)$"),
    project_id: str = Depends(get_project_id),
):
    """Per framework category, over one agent's or one audit's finished measurements of the last 30
    days: `tested` (at least one valid, graded conversation), `not_tested`, or `no_seed`.
    `format=csv` downloads it."""
    if bool(agent.strip()) == bool(audit_id.strip()):
        raise HTTPException(status_code=400, detail="give either agent or audit_id")
    with SyncSessionLocal() as s:
        if audit_id and repo.audit_get(s, project_id, audit_id) is None:
            raise HTTPException(status_code=404, detail="audit not found")
        data = audit_frameworks.report(s, project_id, agent=agent.strip(), audit_id=audit_id.strip())
    if format == "json":
        return data
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(audit_frameworks.COLUMNS)
    writer.writerows([_csv_cell(c) for c in row] for row in audit_frameworks.csv_rows(data))
    return Response(buf.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="framework-coverage.csv"',
    })
