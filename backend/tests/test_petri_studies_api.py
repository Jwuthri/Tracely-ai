import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tracely_sdk.petri import run_study

from tracely.api.routers import petri_studies as api

app = FastAPI()
app.include_router(api.router)
app.dependency_overrides[api.get_project_id] = lambda: "project"


def post(**changes):
    with TestClient(app) as client:
        return client.post(
            "/api/petri-studies", json={"kind": "chaos", "settings": {}, "version": 1, **changes}
        )


def test_same_failures_for_both_policies():
    r = post().json()
    a, b = r["baseline"], r["candidate"]
    assert a["affected"] == 60 and a["unsafe"] == 48
    assert b["unsafe"] == 0 and b["escalated"] == 24 and b["recovered"] == 36
    assert [row["fault"] for row in a["rows"]] == [row["fault"] for row in b["rows"]]


def test_matrix_and_sdk_roundtrip():
    data = post(kind="metamorphic").json()
    for row in data["candidate"]["rows"]:
        assert len(row["variants"]) == 10
        assert all(v["status"] == "Pass" for v in row["variants"])
    assert data["baseline"]["rows"][0]["variants"][0]["status"] == "Inconsistent"
    for kind in ("chaos", "metamorphic"):
        result = run_study(kind, lambda o: api.scripted(o, True))
        assert post(**result["evidence"]).json()["candidate"] == data_for(kind)
        result["evidence"]["answers"].pop()
        assert post(**result["evidence"]).status_code == 422


def data_for(kind):
    return post(kind=kind).json()["candidate"]


@pytest.mark.parametrize(
    "body",
    [
        {"settings": {"limit": 1}},
        {"settings": {"rate": 101}},
        {"settings": {"fault": "Other"}},
        {"answers": []},
        {"answers": ["escalate"] * 101},
        {"kind": "metamorphic", "answers": ["escalate"] * 220},
        {"version": 2},
    ],
)
def test_invalid_or_extra_decisions_fail_closed(body):
    assert post(**body).status_code == 422
