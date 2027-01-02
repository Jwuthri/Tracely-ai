"""S3 / MinIO blob store. The raw OTLP request body is the source of truth:
the API uploads it BEFORE enqueueing (mirrors Langfuse processEventBatch:
nothing is queued unless the blob is durable). The worker reads it back.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import datetime

import boto3
import structlog
from botocore.config import Config

from tracely.config import settings

log = structlog.get_logger()
_client = None
_client_lock = threading.Lock()


def _s3():
    """One client for every thread: using it is thread-safe, creating it is not."""
    global _client
    with _client_lock:
        if _client is None:
            _client = _new_client()
        return _client


def _new_client():
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key_id,
        aws_secret_access_key=settings.s3_secret_access_key,
        # botocore waits 60 s per connect attempt by default. An unreachable store would hold
        # every ingest thread long after the exporter had given up on its request.
        config=Config(
            signature_version="s3v4", s3={"addressing_style": "path"}, connect_timeout=5
        ),
    )


def put_blob(key: str, body: bytes, content_type: str = "application/octet-stream") -> None:
    _s3().put_object(Bucket=settings.s3_bucket, Key=key, Body=body, ContentType=content_type)


def get_blob(key: str) -> bytes:
    return _s3().get_object(Bucket=settings.s3_bucket, Key=key)["Body"].read()


def ensure_bucket() -> None:
    """Create the configured bucket if it doesn't exist (idempotent). Run once at deploy/init time —
    a fresh MinIO/S3 host has no bucket (locally the compose `minio-init` service handles it; on
    Railway/managed S3 the backend pre-deploy step calls this)."""
    client = _s3()
    bucket = settings.s3_bucket
    try:
        client.head_bucket(Bucket=bucket)
        return  # already there
    except Exception:
        pass
    try:
        client.create_bucket(Bucket=bucket)
        print(f"created bucket {bucket}")
    except Exception as e:  # race / already-owned / region quirk — tolerate, the bucket exists
        print(f"ensure_bucket({bucket}): {type(e).__name__} — assuming it already exists")


def event_blob_key(project_id: str, batch_id: str, content_type: str) -> str:
    ext = "pb" if "x-protobuf" in content_type else "json"
    return f"{settings.s3_event_prefix}{project_id}/otlp/{batch_id}.{ext}"


def assistant_blob_key(project_id: str, attachment_id: str) -> str:
    """Where a file dropped into the chat widget lives. Under the project's own prefix on
    purpose: `delete_project_blobs` then takes attachments with the workspace, with no second
    list of places customer bytes hide."""
    return f"{settings.s3_event_prefix}{project_id}/assistant/{attachment_id}"


def audit_blob_key(project_id: str, name: str) -> str:
    """Where an audit's own artifacts live (a finished rollout's checkpoint). Under the project's
    prefix on purpose, so deleting the workspace deletes them (`delete_project_blobs`)."""
    return f"{settings.s3_event_prefix}{project_id}/audits/{name}"


def get_blob_typed(key: str) -> tuple[bytes, str]:
    """Bytes plus the content type they were stored with — what serving a file back needs."""
    obj = _s3().get_object(Bucket=settings.s3_bucket, Key=key)
    return obj["Body"].read(), obj.get("ContentType") or "application/octet-stream"


def _delete_prefix(prefix: str, before: datetime | None = None) -> int:
    """Delete every object under one key prefix — only those written before `before`, when given.
    Returns how many went.

    RAISES on failure, including the per-key `Errors` a `delete_objects` call reports without
    raising. This used to swallow everything and return 0, and run inside the HTTP request: on a
    workspace with 108k bodies, MinIO alone took 197 s to *list* the prefix, the request outlived
    the browser, a deploy killed it, and 2 GB stayed in the bucket with nothing to say so. It now
    only runs in `tracely.purge_project`, which retries — so failing loudly is what makes it finish.

    `before` is what makes a background purge safe on a workspace that keeps ingesting: a wipe
    deletes the bodies that existed when the user pressed the button, never the ones that
    arrived while the purge was queued.
    """
    client = _s3()
    removed = 0
    for page in client.get_paginator("list_objects_v2").paginate(
        Bucket=settings.s3_bucket, Prefix=prefix
    ):
        batch = [
            {"Key": o["Key"]}
            for o in page.get("Contents", [])
            if before is None or o["LastModified"] < before
        ]
        if not batch:
            continue
        # delete_objects caps at 1000 keys, which is exactly one page's default maximum.
        res = client.delete_objects(Bucket=settings.s3_bucket, Delete={"Objects": batch})
        if res.get("Errors"):
            raise RuntimeError(f"delete_objects under {prefix!r}: {res['Errors'][:3]}")
        removed += len(batch)
    return removed


def project_ids_in_storage() -> set[str]:
    """Every project id that owns at least one object, at any of the three depths a project's
    keys live at. Delimiter listing — a handful of entries, not the objects themselves."""
    base = settings.s3_event_prefix
    client = _s3()
    found: set[str] = set()
    for sub in ("", "fixtures/", "cases/"):
        for page in client.get_paginator("list_objects_v2").paginate(
            Bucket=settings.s3_bucket, Prefix=f"{base}{sub}", Delimiter="/"
        ):
            for cp in page.get("CommonPrefixes", []):
                name = cp["Prefix"][len(base) + len(sub) :].rstrip("/")
                if name and not (sub == "" and name in ("fixtures", "cases")):
                    found.add(name)
    return found


def otlp_blob_keys(project_id: str, since: datetime) -> Iterator[str]:
    """Keys of one project's raw OTLP bodies written at or after `since`."""
    for page in _s3().get_paginator("list_objects_v2").paginate(
        Bucket=settings.s3_bucket, Prefix=f"{settings.s3_event_prefix}{project_id}/otlp/"
    ):
        for o in page.get("Contents", []):
            if o["LastModified"] >= since:
                yield o["Key"]


def delete_otlp_blobs(project_id: str, before: datetime) -> int:
    """Delete one project's raw OTLP bodies written before `before` — and ONLY those. Not
    `delete_project_blobs`: that also takes `fixtures/` and `cases/`, which a promoted regression
    case needs long after its source trace has expired."""
    return _delete_prefix(f"{settings.s3_event_prefix}{project_id}/otlp/", before)


def delete_audit_snapshots(project_id: str, rollout_id: str) -> int:
    """Delete one audit rollout's sandbox snapshots (`audit_blob_key(…, "snapshots/<id>/…")`).
    Only the running rollout reads them, so they go when it ends."""
    return _delete_prefix(audit_blob_key(project_id, f"snapshots/{rollout_id}/"))


def delete_project_blobs(
    project_id: str, *, traces_only: bool = False, before: datetime | None = None
) -> int:
    """Delete a project's blobs. Returns how many objects went.

    The blobs are the source of truth — the customer's payloads verbatim — so anything that
    promises to delete traces has to come through here, or the bytes outlive the thing the
    customer asked us to remove. That is not just disk: a wiped workspace whose raw OTLP bodies
    are all still in the bucket has not actually been wiped.

    Two prefixes, because a project's keys live at two depths (`event_blob_key`,
    `regression_service`): `{prefix}{project}/…` for uploads, `{prefix}fixtures/{project}/…` for
    promoted regression bundles.

    `traces_only` is the Data → wipe half: raw OTLP bodies, the fixture bundles of the cases it
    deletes and what audit runs left (transcripts, screen recordings, sandbox snapshots), but NOT
    `{project}/assistant/` — chat attachments are not traces — nor `{project}/audits/assets/`, the
    files the kept seeds attach: that wipe keeps the workspace's configuration. A workspace delete
    takes everything.
    """
    base = settings.s3_event_prefix
    prefixes = [f"{base}{project_id}/"]
    if traces_only:
        prefixes = [f"{base}{project_id}/otlp/"] + [
            audit_blob_key(project_id, f"{kind}/") for kind in ("rollouts", "recordings", "snapshots", "frames")
        ]
    return (
        sum(_delete_prefix(p, before) for p in prefixes)
        + _delete_prefix(f"{base}fixtures/{project_id}/", before)
        # the durable case artifacts (`domain/regression/artifact.py`) — deleted with the cases
        + _delete_prefix(f"{base}cases/{project_id}/", before)
    )


def open_recording(project_id: str, asset: str, byte_range: str = "") -> dict:
    """Read only the bytes the player requested. The caller closes the response body."""
    return _s3().get_object(
        Bucket=settings.s3_bucket, Key=audit_blob_key(project_id, f"recordings/{asset}"),
        **({"Range": byte_range} if byte_range else {}),
    )


def replay_objects(project_id: str) -> Iterator[dict]:
    root = audit_blob_key(project_id, "")
    client = _s3()
    for folder in ("recordings", "frames", "assets"):
        for page in client.get_paginator("list_objects_v2").paginate(
            Bucket=settings.s3_bucket, Prefix=root + folder + "/"
        ):
            for obj in page.get("Contents", []):
                yield {**obj, "path": obj["Key"][len(root):]}


def delete_replay_object(project_id: str, obj: dict) -> bool:
    """Recheck the exact version from the listing before removing a media object."""
    from botocore.exceptions import ClientError

    key = obj["Key"]
    if not any(key.startswith(audit_blob_key(project_id, f"{kind}/")) for kind in ("frames", "recordings")):
        raise ValueError("Not replay media")
    client = _s3()
    try:
        meta = client.head_object(Bucket=settings.s3_bucket, Key=key)
        # HEAD uses whole HTTP seconds, while MinIO lists fractional seconds.
        listed = obj["LastModified"]
        if meta["LastModified"] not in (listed, listed.replace(microsecond=0)) or meta["ETag"] != obj["ETag"]:
            return False
        client.delete_object(Bucket=settings.s3_bucket, Key=key, IfMatch=obj["ETag"])
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] in (404, 412):
            return False
        raise
    return True
