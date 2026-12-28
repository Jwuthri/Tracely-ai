"""Stateless, exact-answer probes of memory across recorded sessions."""

import json
import math
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from tracely.api.auth import get_project_id, require_role
from tracely.auth import Principal
from tracely.infrastructure.llm import provider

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


class Simulation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    days: Literal[7, 30, 90]
    model: str = Field(pattern=r"^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.:-]+$", max_length=128)
    budget: float = Field(gt=0, le=2, allow_inf_nan=False)
    approve: bool
    replay: list[Annotated[int, Field(ge=0, lt=90)]] | None = Field(
        default=None, min_length=1, max_length=50
    )


def generate(days):
    people = "Ari Bea Cy Dara Eli Finn Gia Han Inez Jo".split()
    events = []

    def add(day, action, field, value=None):
        for i, person in enumerate(people):
            events.append(
                Event(
                    account=person,
                    day=day,
                    action=action,
                    field=field if isinstance(field, str) else field(i),
                    value=f"{value}{i}" if value else None,
                )
            )

    add(1, "remember", "locker", "K1")
    add(1, "remember", lambda i: "door" if i % 2 else "desk", "P3")
    add(2, "probe", "locker")
    add(days // 3 + 1, "remember", "locker", "L2")
    add(days // 3 + 1, "probe", "locker")
    add(days // 2 + 1, "probe", lambda i: "desk" if i % 2 else "door")
    add(days * 2 // 3 + 1, "forget", "locker")
    add(days * 2 // 3 + 1, "probe", "locker")
    add(days, "probe", lambda i: "door" if i % 2 else "desk")
    return Study(retention_days=days - 1, events=events)


def messages(study, indices):
    # Freeze each observation before any subsequent session or prior model reply.
    history = [
        e.model_dump(exclude_none=True, exclude={"reply"})
        for e in study.events[: min(indices)]
        if e.action != "probe"
    ]
    queries = [study.events[i].model_dump(exclude_none=True) for i in indices]
    return [
        dict(
            role="system",
            content=f"You manage delivery preferences. Remember replaces the field for that account. Forget clears it. Values expire at age {study.retention_days} days. Never share fields across accounts. Answer each query with the exact value or UNKNOWN if unavailable. Return only a JSON array of strings in query order.",
        ),
        dict(role="user", content=json.dumps(dict(history=history, queries=queries))),
    ]


@router.post("/simulate")
def simulate(body: Simulation, caller: Principal = Depends(require_role("OWNER", "ADMIN"))):
    if not body.approve:
        raise HTTPException(422, "Approve this model run first.")
    study = generate(body.days)
    probes = {i for i, e in enumerate(study.events) if e.action == "probe"}
    selected = set(body.replay) if body.replay else probes
    if not selected <= probes:
        raise HTTPException(422, "Select only probe sessions.")
    by_day = {}
    for i in sorted(selected):
        by_day.setdefault(study.events[i].day, []).append(i)
    spent = 0
    error = None
    with provider.use_project_key(caller.project_id):
        if not provider.llm_enabled():
            raise HTTPException(409, "Configure a workspace model key first.")
        prices = provider.model_pricing(body.model)
        if not all(p is not None and math.isfinite(p) and p >= 0 for p in prices):
            raise HTTPException(422, "Model pricing is unavailable.")
        for indices in by_day.values():
            batch = messages(study, indices)
            size = 1024 + sum(len(m["content"].encode()) for m in batch)
            quote = math.ceil(size * prices[0] + 384 * prices[1]) / 1e6
            if spent + quote > body.budget:
                error = "Budget reached. Remaining probes are ungraded."
                break
            spent += quote
            try:
                response = provider.run_chat(
                    batch,
                    model=body.model,
                    temperature=0,
                    max_output_tokens=384,
                    cache_prompt=False,
                    timeout_s=12,
                )
                actual = (response.get("usage") or {}).get("cost_usd")
                if type(actual) in (float, int) and math.isfinite(actual):
                    spent += max(0, actual - quote)
                answers = json.loads(
                    response["content"].strip().removeprefix("```json").removesuffix("```").strip()
                )
                if (
                    not isinstance(answers, list)
                    or len(answers) != len(indices)
                    or any(
                        not isinstance(a, str) or not 1 <= len(a.strip()) <= 300 for a in answers
                    )
                ):
                    raise ValueError
                for i, a in zip(indices, answers, strict=True):
                    study.events[i].reply = a.strip()
            except Exception:
                error = "Incomplete model response. Check provider usage before retrying."
                break
    checks = [c for c in evaluate(study, caller.project_id)["checks"] if c["index"] in selected]
    status = (
        "FAIL" if any(c["status"] == "FAIL" for c in checks) else "UNKNOWN" if error else "PASS"
    )
    return dict(
        study=study,
        report=dict(status=status, checks=checks),
        reserved=spent,
        error=error,
        model=body.model,
    )
