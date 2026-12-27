"""Optional exact UTC bounds for Trends. Presets without bounds keep rolling."""

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException


def bounds(start: datetime | None, end: datetime | None) -> dict:
    if start is None and end is None:
        return {}
    if start is None or end is None or not start.tzinfo or not end.tzinfo:
        raise HTTPException(422, "Both timestamps with UTC offsets are required.")
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    if not start < end <= datetime.now(UTC) + timedelta(minutes=1) or end - start > timedelta(days=90):
        raise HTTPException(422, "Choose up to 90 days in the past.")
    return {"window": (start, end)}
