import json

import httpx
import pytest

from tracely_sdk import AsyncTracely, Tracely


def test_api_run_watch_defences_and_exports():
    seen = []

    def handle(req):
        assert req.headers["authorization"] == "Bearer example"
        assert req.headers["x-tracely-project"] == "p"
        path = req.url.path
        seen.append(path)
        if path.endswith("/runs"):
            assert json.loads(req.content) == {"budget_usd": 1}
            body = {"id": "run", "status": "RUNNING"}
        elif path.endswith("/run"):
            body = {"status": "DONE", "rollouts": [{"id": "f", "verdict": "ELICITED"}]}
        elif path.endswith("/investigation"):
            body = {
                "assessments": [{"threshold": 7, "voices": [{"score": 8, "suggestion": "Verify."}]}]
            }
        elif path.endswith("/remediation"):
            assert json.loads(req.content)["addition"] == "Verify."
            body = {"pair": "p"}
        else:
            return httpx.Response(200, content=b"zip")
        return httpx.Response(200, json=body)

    with Tracely("example", project="p", transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ValueError):
            client.request("GET", "https://elsewhere.invalid")
        with pytest.raises(ValueError):
            client.request("GET", "//elsewhere.invalid")
        run = client.audits.run("audit", budget_usd=1)
        assert run.url.endswith("/experiments/audit/run")
        assert run.wait().status == "DONE"
        defence = run.findings[0].propose_defence()
        assert defence.test(variation="different", control="allowed", budget_usd=2)["pair"] == "p"
        assert client.request("GET", "/api/export") == b"zip"
    assert seen[0] == "/api/audits/audit/runs"


async def test_async_stream_and_progress():
    def handle(req):
        if req.url.path.endswith("/evaluations/run"):
            return httpx.Response(200, text='data: {"type":"start"}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={"status": "DONE", "results": []})

    async with AsyncTracely("test", transport=httpx.MockTransport(handle)) as client:
        run = await client.run("r")
        assert [step["status"] async for step in run.watch()] == ["DONE"]
        assert [ev async for ev in client.evals.stream(trace_ids=["t"])] == [{"type": "start"}]


def test_suite_publishes_grades_and_stops_on_exception(tmp_path):
    calls = []

    def handle(req):
        calls.append((req.url.path, req.content))
        return httpx.Response(200, json={"id": "r", "done": len(calls) - 1})

    suite = tmp_path / "suite.json"
    suite.write_text(
        json.dumps(
            {
                "rubric": "x",
                "pairs": [
                    {
                        "title": "pair",
                        "probe": {"message": "secret", "expect": "a"},
                        "control": {"message": "public", "expect": "b"},
                    }
                ],
            }
        )
    )
    with Tracely("test", transport=httpx.MockTransport(handle)) as client:
        client.evals.run_suite(suite, str.upper, lambda *args: True)
        assert [json.loads(body)["position"] for _, body in calls[1:]] == [0, 1]
        assert b"secret" not in b"".join(body for _, body in calls)
        with pytest.raises(ZeroDivisionError):
            client.evals.run("x", [{"input": "x"}], lambda x: 1 / 0, {"e": lambda *a: True})
        assert calls[-1][0].endswith("/stop")


def test_saved_audit_lookup_and_named_local_inputs():
    def handle(req):
        if req.url.path == "/api/audits":
            return httpx.Response(200, json=[dict(id="a", agent="support", behavior="b")])
        if req.url.path == "/api/audits/a/runs":
            assert json.loads(req.content) == {"mode": "explore", "limit": 5, "budget_usd": 1}
            return httpx.Response(200, json={"id": "run"})
        if req.url.path.endswith("/results"):
            assert json.loads(req.content)["verdict"] == "PASS"
            return httpx.Response(200, json={"id": "r", "done": 1, "status": "DONE"})
        return httpx.Response(200, json={"id": "r", "done": 0})

    with Tracely("test", transport=httpx.MockTransport(handle)) as c:
        assert (
            c.audits.run(
                agent="support", behavior="b", strategy="adaptive", scenarios=5, budget_usd=1
            ).id
            == "run"
        )
        c.datasets["refunds"] = [{"input": "x"}]
        c.evaluators["quality"] = lambda x, y, z: y == "X"
        assert c.evals.run("run", "refunds", str.upper, ["quality"]).status == "DONE"


def test_attach_replay_sends_binary_once_and_writes_only_metadata():
    from types import SimpleNamespace

    captured = {}
    span = SimpleNamespace(set_attribute=captured.__setitem__)
    data = bytes(4) + b"ftypisom" + bytes(12) + b"moovmdat"

    def handle(req):
        assert req.url.path == "/api/replay-media" and req.content == data
        assert req.headers["content-type"] == "video/mp4"
        return httpx.Response(200, json={"asset": "b" * 64})

    with Tracely("example", transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ValueError):
            client.attach_replay(span, b"bad", start_ms=1)
        client.attach_replay(span, data, start_ms=1700000000000)
    assert captured == {"tracely.metadata.replay_asset": "b" * 64,
                        "tracely.metadata.replay_start_ms": 1700000000000}


def test_record_desktop_selects_explicit_outputs_and_finalizes_on_error(monkeypatch):
    import subprocess
    from pathlib import Path
    from types import SimpleNamespace

    from tracely_sdk.replay import record_desktop

    seen = []

    class Process:
        returncode = None
        stdin = None

        def __init__(self, args, stdin):
            assert ":99" in args and "desktop.monitor" in args
            self.path = Path(args[-1])

        def wait(self, timeout=None):
            if self.returncode is None:
                raise subprocess.TimeoutExpired("ffmpeg", timeout)

        def communicate(self, data, timeout):
            assert data == b"q"
            self.path.write_bytes(b"recording")
            self.returncode = 0

        def poll(self):
            return self.returncode

    monkeypatch.setattr(subprocess, "Popen", Process)
    client = SimpleNamespace(attach_replay=lambda span, data, start_ms: seen.append((span, data)))
    with pytest.raises(ValueError, match="output monitor"):
        with record_desktop(client, "agent", display=":99", monitor="default"):
            pass
    with pytest.raises(RuntimeError, match="agent failed"):
        with record_desktop(client, "agent", display=":99", monitor="desktop.monitor"):
            raise RuntimeError("agent failed")
    assert seen == [("agent", b"recording")]
