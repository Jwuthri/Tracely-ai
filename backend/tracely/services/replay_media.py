"""Bounded project-scoped recordings. Only references appear in checkpoints and traces."""

import hashlib

from tracely.infrastructure.blob import s3 as blobstore

MAX_BYTES = 64 * 1024 * 1024


def store(project_id: str, data: bytes) -> str:
    if (
        not 24 <= len(data) <= MAX_BYTES
        or data[4:8] != b"ftyp"
        or b"moov" not in data
        or b"mdat" not in data
    ):
        raise ValueError("Expected an MP4 recording up to 64 MiB")
    asset = hashlib.sha256(data).hexdigest()
    blobstore.put_blob(
        blobstore.audit_blob_key(project_id, f"recordings/{asset}"), data, "video/mp4"
    )
    return asset
