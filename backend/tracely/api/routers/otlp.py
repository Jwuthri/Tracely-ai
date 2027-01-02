"""OTLP/HTTP traces endpoint. Blob-first ingestion then enqueue (see process_batch)."""

from __future__ import annotations

import zlib

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from tracely.api.auth import get_project_id
from tracely.config import settings
from tracely.infrastructure.db.session import get_session
from tracely.otel import OtlpDecodeError, decode_request
from tracely.otel.parser import has_live_spans
from tracely.services import audit_traffic
from tracely.services.ingestion_diagnostics import record_rejection
from tracely.services.ingestion_service import ingest_otlp
from tracely.services.quota_service import quota_gate

router = APIRouter()


# Real exporters send one gzip member. A few are tolerated; thousands of empty ones are only a
# way to make the inflate loop copy the remaining input once per member.
_MAX_GZIP_MEMBERS = 16


def _inflate(raw: bytes, content_encoding: str, limit: int) -> bytes:
    """Undo `Content-Encoding`. OTLP/HTTP exporters gzip by default (the Collector's `otlphttp`,
    any SDK with OTEL_EXPORTER_OTLP_COMPRESSION=gzip). The size limit applies to the inflated
    bytes too, so a small compressed body cannot expand into an unbounded one. CPU-bound: call
    it off the event loop."""
    encoding = content_encoding.strip().lower()
    if encoding in ("", "identity"):
        return raw
    if encoding != "gzip":
        raise HTTPException(status_code=415, detail=f"unsupported Content-Encoding: {encoding}")
    parts: list[bytes] = []
    size = 0
    rest = raw
    for _ in range(_MAX_GZIP_MEMBERS):  # a gzip stream may be several concatenated members
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)  # gzip framing
        try:
            part = inflater.decompress(rest, limit + 1 - size)
        except zlib.error:
            raise HTTPException(status_code=400, detail="body is not valid gzip") from None
        size += len(part)
        if size > limit:
            raise HTTPException(status_code=413, detail="trace payload too large")
        if not inflater.eof:
            raise HTTPException(status_code=400, detail="gzip body is truncated")
        parts.append(part)
        rest = inflater.unused_data
        if not rest.strip(b"\x00"):  # end of input, or the zero padding gzip allows after it
            return b"".join(parts)
    raise HTTPException(status_code=400, detail="too many gzip members")


@router.post("/v1/traces")
async def otlp_traces(
    request: Request,
    project_id: str = Depends(get_project_id),
    session: AsyncSession = Depends(get_session),
) -> Response:
    try:
        return await _accept(request, project_id, session)
    except HTTPException as exc:
        await record_rejection(project_id, exc.status_code)
        raise
    except Exception:
        await record_rejection(project_id, 500)
        raise


def _is_production(project_id: str, raw: bytes, content_type: str) -> bool:
    req = decode_request(raw, content_type)
    return has_live_spans(req, audit_traffic.in_request(project_id, req))


async def _accept(request: Request, project_id: str, session: AsyncSession) -> Response:
    # Hosted-cloud quota (no-op unless BILLING_ENABLED): over the plan's monthly cap → 429 with
    # Retry-After, before we even read the body. Fail-open on any infra error — a quota is a
    # product limit, not a security boundary, and an outage must not drop customer traces.
    await quota_gate(project_id, session)
    # Reject oversized posts BEFORE reading the body into memory (cheap Content-Length pre-check),
    # then enforce again on the actual bytes in case the header lies / is absent (chunked uploads).
    limit = settings.max_ingest_bytes
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise HTTPException(status_code=413, detail="trace payload too large")
    raw = await request.body()
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail="trace payload too large")
    raw = await run_in_threadpool(
        _inflate, raw, request.headers.get("content-encoding", ""), limit
    )
    content_type = request.headers.get("content-type", "application/x-protobuf")
    # A 200 tells the exporter the batch is safe and it never resends it, so only acknowledge a
    # body the worker will be able to decode. Malformed input is the client's to fix: 400.
    try:
        live = await run_in_threadpool(_is_production, project_id, raw, content_type)
    except OtlpDecodeError as e:
        raise HTTPException(status_code=400, detail=f"not a valid OTLP trace export: {e}") from None
    # ingest_otlp does sync S3 put + Celery enqueue -> offload from the event loop
    await run_in_threadpool(ingest_otlp, project_id, content_type, raw, live)
    # An empty ExportTraceServiceResponse uses the same encoding as the request.
    if "json" in content_type.lower():
        return Response(status_code=200, media_type="application/json", content=b"{}")
    return Response(status_code=200, media_type="application/x-protobuf", content=b"")
