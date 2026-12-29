"""Stable content hashes. Several are stored, so changing the encoding invalidates saved evidence."""

import hashlib
import json


def digest(*values: str) -> str:
    """Hash of strings joined by NUL, so ("ab", "c") and ("a", "bc") differ."""
    return hashlib.sha256("\0".join(values).encode()).hexdigest()


def json_digest(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
