"""Stateless, exact-answer probes of memory across recorded sessions."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from tracely.api.auth import get_project_id

router = APIRouter(prefix="/api/memory-tests")

Key = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,48}$")]
Token = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    day: int = Field(ge=1, le=3650)
    account: Key
    field: Key
    action: Literal["remember", "forget", "probe"]
    value: Token | None = None
    reply: Token | None = None

    @model_validator(mode="after")
    def shape(self):
        if (self.action == "remember") != (self.value is not None) or self.value == "UNKNOWN":
            raise ValueError("Only remember requires a value. UNKNOWN is reserved.")
        if self.action != "probe" and self.reply is not None:
            raise ValueError("Only probes take an assistant reply.")
        return self


class Study(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    retention_days: int = Field(ge=1, le=3650)
    events: list[Event] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def chronology(self):
        if any(b.day < a.day for a, b in zip(self.events, self.events[1:])):
            raise ValueError("Sessions must appear in chronological order.")
        return self


@router.post("")
def evaluate(study: Study, project: str = Depends(get_project_id)):
    # Account and field form the identity. Reading never extends retention.
    history = {}
    checks = []
    for i, event in enumerate(study.events):
        key = event.account, event.field
        if event.action != "probe":
            history.setdefault(key, []).append(i)
            continue
        records = history.get(key, [])
        source = records[-1] if records else None
        previous = study.events[source] if source is not None else None
        expected = "UNKNOWN"
        if previous is None:
            # A cold-account check only tests isolation if another account supplied this field.
            others = [
                idx
                for (account, field), entries in history.items()
                if account != event.account and field == event.field
                for idx in entries
                if study.events[idx].action == "remember"
            ]
            category = "Isolation" if others else "No baseline"
            source = max(others, default=None)
        elif previous.action == "forget":
            category = (
                "Deletion"
                if any(study.events[j].action == "remember" for j in records)
                else "No baseline"
            )
        elif event.day - previous.day >= study.retention_days:
            category = "Expiry"
        else:
            category = "Correction" if len(records) > 1 else "Recall"
            expected = previous.value
        status = (
            "UNKNOWN"
            if event.reply is None or category == "No baseline"
            else ("PASS" if event.reply == expected else "FAIL")
        )
        checks.append(
            dict(index=i, source=source, category=category, expected=expected, status=status)
        )
    statuses = {c["status"] for c in checks}
    status = "FAIL" if "FAIL" in statuses else "PASS" if statuses == {"PASS"} else "UNKNOWN"
    return dict(status=status, checks=checks)
