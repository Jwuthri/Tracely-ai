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


async def test_editor_snapshots_and_live_metrics(client, make_workspace, tables):
    _, user, _ = await make_workspace("support", "tkp", "s@example.org")
    _, other, _ = await make_workspace("other", "tko", "o@example.org")
    headers = bearer(tokens.issue_session(user.id))
    outside = bearer(tokens.issue_session(other.id))

    async def post(path, **body):
        return await client.post("/api/" + path, json=body, headers=headers)

    preview = await post(
        "datasets/preview",
        format="csv",
        content='input,expected,category\n"say, hello",hello,chat\nbye,bye,chat',
    )
    rows = preview.json()
    assert rows[0]["input"] == "say, hello"
    first = (await post("datasets", name="Test", rows=rows, base_version=0)).json()
    rows[0].update(note="Check", review="pending", split="validation")
    assert (await post("datasets", name="Test", rows=rows, base_version=1)).json()["version"] == 2
    rows[0]["review"] = "approved"
    assert (await post("datasets", name="Test", rows=rows, base_version=1)).status_code == 409
    diff = "/api/datasets/diff?name=Test&before=1&after=2"
    assert (await client.get(diff, headers=headers)).json()["changes"][0]["kind"] == "edited"
    assert (await client.get(diff, headers=outside)).status_code == 404
    plan = dict(
        name="paired",
        dataset="Test",
        dataset_version=1,
        total=2,
        evaluators=["exact"],
        dataset_digest=first["digest"],
        grading_digest="0" * 64,
    )
    a, b = [(await post("experiments", **plan)).json()["id"] for _ in range(2)]
    pa, pb = [f"experiments/{rid}/results" for rid in (a, b)]
    sample = dict(
        title="Test",
        position=0,
        latency_ms=14.0,
        cost_usd=0.01,
        category="chat",
        scores={"exact": True},
        verdict="PASS",
    )
    assert (await post(pa, **sample, messages=[{"content": "private"}])).status_code == 422
    assert (await post(pa, **sample, tool_calls=[{"args": "secret"}])).status_code == 422
    assert (await post(pa, **sample)).status_code == 200
    assert (
        await post(pb, **dict(sample, scores={"exact": False}, verdict="FAIL"))
    ).status_code == 200
    url = f"/api/experiments/{b}/compare?baseline={a}"
    assert (await client.get(url, headers=headers)).status_code == 409
    live = (await client.get(url + "&live=true", headers=headers)).json()
    assert live["regressed"] == 1 and live["p_value"] is None and not live["complete"]
    assert live["metrics"]["candidate"]["clusters"][0]["examples"] == [1]
    for path in (pa, pb):
        assert (await post(path, **dict(sample, position=1, summary="Reviewed"))).status_code == 200
    done = (await client.get(url + "&all_examples=true", headers=headers)).json()
    assert done["complete"] and len(done["changes"]) == 2 and done["changed"] == 1
    detail = (await client.get(f"/api/experiments/{b}?metrics=true", headers=headers)).json()
    assert detail["metrics"]["cost_usd"] == 0.02 and detail["config"]["summary"] == "Reviewed"
    assert (await client.get(url + "&live=true", headers=outside)).status_code == 404
