import pytest_asyncio
from sqlalchemy import select
from tracely.api.main import app
from tracely.auth import tokens
from tracely.infrastructure.db import models as m


def bearer(token):
    return {"Authorization": "Bearer " + token}


@pytest_asyncio.fixture
async def tables(engine):
    async with engine.begin() as conn:
        await conn.run_sync(
            m.Base.metadata.create_all,
            tables=[
                x.__table__
                for x in (
                    m.DatasetVersion,
                    m.ExperimentKey,
                    m.PythonRun,
                    m.PythonResult,
                    m.AuditRun,
                    m.GateRun,
                )
            ],
        )


async def test_sdk_catalog_and_scoped_live_flow(client, make_workspace, tables, session):
    proj, user, _ = await make_workspace("test", "tk1", "test@a.io")
    _, other, _ = await make_workspace("test2", "tk2", "test2@a.io")
    headers = bearer(tokens.issue_session(user.id))
    outsider = bearer(tokens.issue_session(other.id))
    path = "/api/experiment-keys"
    plan = dict(name="QA", scopes=["read", "publish"])
    assert (await client.post(path, json=plan, headers=bearer("tk1"))).status_code == 403
    response = await client.post(path, json=plan, headers=headers)
    assert response.status_code == 200, response.text
    key = response.json()
    assert key["key"] not in (await client.get(path, headers=headers)).text
    assert (await session.scalar(select(m.ExperimentKey))).digest != key["key"]
    auth = bearer(key["key"])
    catalog = await client.get("/api/sdk/operations", headers=auth)
    assert catalog.status_code == 200, catalog.text
    expected = {
        (verb.upper(), url)
        for url, spec in app.openapi()["paths"].items()
        for verb, op in spec.items()
        if isinstance(op, dict) and "operationId" in op
    }
    assert {(r["method"], r["path"]) for r in catalog.json()} == expected
    assert len({r["id"] for r in catalog.json()}) == len(expected)
    assert (await client.post(path, json=plan, headers=auth)).status_code == 403
    assert (await client.post("/api/audits/a/runs", json={}, headers=auth)).status_code == 403
    assert (
        await client.get("/api/experiments", headers={**auth, "X-Tracely-Project": "else"})
    ).status_code == 403
    run = (
        await client.post("/api/experiments", json={"name": "Test", "total": 2}, headers=auth)
    ).json()
    url = "/api/experiments/" + run["id"]
    assert (await client.get(url, headers=outsider)).status_code == 404
    assert (await client.get("/api/experiments", headers=outsider)).json() == []
    row = {"position": 0, "title": "First", "verdict": "FAIL"}

    async def log(**kw):
        return await client.post(url + "/results", json={**row, **kw}, headers=auth)

    assert (await log(input="hidden")).status_code == 422
    assert (await log()).json()["done"] == 1
    assert (await log()).status_code == 409
    assert (await client.get("/api/experiments", headers=headers)).json()[0]["failed"] == 1
    assert (await log(position=1, verdict="INCOMPLETE")).json()["status"] == "DONE"
    assert len((await client.get(url + "?offset=1", headers=auth)).json()["results"]) == 1
    assert len((await client.get(url + "?failures=true", headers=auth)).json()["results"]) == 1
    session.add(
        m.AuditRun(
            id="run",
            audit_id="a",
            project_id=proj.id,
            config={
                "audit_name": "Review",
                "target": {"model": "model", "system_prompt": "private"},
            },
            summary={"verdicts": {"ELICITED": 1}},
        )
    )
    session.add(m.GateRun(id="gate", agent_id="agent", project_id=proj.id))
    await session.commit()
    listing = (await client.get("/api/experiments", headers=auth)).json()
    assert {r["kind"] for r in listing} == {"gate", "audit", "python"}
    assert next(r for r in listing if r["kind"] == "audit")["failed"] == 1
    assert "private" not in str(listing)
    await client.delete(path + "/" + key["id"], headers=headers)
    assert (await client.get(url, headers=auth)).status_code == 401


async def test_sdk_end_to_end_and_operation_parity(client, make_workspace, tables):
    import asyncio
    import httpx
    from tracely_sdk import Tracely

    _, user, _ = await make_workspace("sdk", "tksdk", "sdk@example.org")
    headers = bearer(tokens.issue_session(user.id))
    reply = await client.post(
        "/api/experiment-keys",
        json={"name": "Notebook", "scopes": ["read", "publish"]},
        headers=headers,
    )
    loop = asyncio.get_running_loop()

    def send(req):
        # Exercise the real SDK HTTP contract through the isolated ASGI app.
        response = asyncio.run_coroutine_threadsafe(
            client.request(
                req.method, req.url.raw_path.decode(), content=req.read(), headers=req.headers
            ),
            loop,
        ).result(timeout=15)
        return httpx.Response(
            response.status_code,
            content=response.content,
            headers={"content-type": "application/json"},
        )

    def run():
        with Tracely(
            reply.json()["key"], endpoint="http://test", transport=httpx.MockTransport(send)
        ) as sdk:
            operations = sdk.operations()
            assert len(operations) == len(set(dir(sdk.api)))
            for op in operations:
                assert op.name.isidentifier()
                assert callable(getattr(sdk.api, op.name))
            visits = []

            def agent(text):
                visits.append(sdk.api.get_experiments()[0]["done"])
                return text.upper()

            data = [{"input": "one", "expected": "ONE"}, {"input": "two", "expected": "bad"}]
            run = sdk.evals.run("Python", data, agent, {"exact": lambda q, r, e: r == e})
            assert visits == [0, 1]
            assert run.wait().data["failed"] == 1
            assert run.url.endswith("/experiments/python/" + run.id)
            assert [x["output"] for x in run.results()] == ["", ""]
            assert sdk.api.get_experiments_by_rid(rid=run.id)["status"] == "DONE"
            assert (
                sdk.evals.rerun(
                    run.id, dataset=data, target=agent, evaluators={"exact": lambda *args: True}
                ).data["passed"]
                == 2
            )

            import tracely_sdk as tr

            original = tr.dataset("Refunds", data).save(sdk)
            assert original.save(sdk).version == 1
            new = original.extend([dict(input="three", expected="THREE")]).save(sdk)
            assert new.version == 2 and tr.dataset("Refunds", client=sdk).digest == new.digest
            assert tr.dataset("Refunds", version=1, client=sdk).rows == data
            assert "rows" not in sdk.list_datasets()[0]

            @tr.evaluator
            def exact(output, expected):
                return output == expected

            trial = tr.experiment(
                "Test", original, {"old": str.lower, "new": str.upper}, [exact], client=sdk
            ).run()
            left, right = trial.runs.values()
            report = sdk.compare(left.id, right.id, kind="python")
            assert report["fixed"] == 1 and report["changes"][0]["candidate"]["output"] == ""
            assert report["p_value"] == trial.compare()["p_value"]
            assert left.id in trial.url and right.id in trial.url
            import pytest

            with pytest.raises(httpx.HTTPStatusError):
                sdk.compare(run.id, right.id, kind="python")

    await asyncio.to_thread(run)
