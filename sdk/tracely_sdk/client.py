"""Workspace API and tracked experiments. No global tracing or connection state."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator
from urllib.parse import quote

import httpx


def segment(value: str) -> str:
    if not value or value in (".", "..") or "/" in value:
        raise ValueError("Expected a single non-empty path segment")
    return quote(value, safe="")


@dataclass(frozen=True)
class Operation:
    id: str
    method: str
    path: str
    summary: str
    parameters: list[str]
    scope: str | None

    @property
    def name(self) -> str:
        route = self.path.removeprefix("/api/")
        return (
            self.method.lower()
            + "_"
            + re.sub(r"[^a-zA-Z0-9]+", "_", route.replace("{", "by_")).strip("_")
        )

    def bind(self, **path: str) -> str:
        if set(path) != set(re.findall(r"{([^}]+)}", self.path)):
            raise ValueError(f"Supply path parameters for {self.path}")
        return self.path.format(**{k: segment(v) for k, v in path.items()})


class Tracely:
    """Use as a context manager. API and UI may have different origins."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        endpoint: str | None = None,
        ui_url: str | None = None,
        project: str | None = None,
        timeout: float = 60,
        transport: httpx.BaseTransport | None = None,
    ):
        token = api_key or os.getenv("TRACELY_KEY")
        if not token:
            raise ValueError("Set TRACELY_KEY or pass api_key")
        self.ui_url = (ui_url or os.getenv("TRACELY_UI_URL") or "http://localhost:3000").rstrip("/")
        headers = {"Authorization": f"Bearer {token}"}
        project = project or os.getenv("TRACELY_PROJECT")
        if project:
            headers["X-Tracely-Project"] = project
        self._http = httpx.Client(
            base_url=(endpoint or os.getenv("TRACELY_API") or "http://localhost:8000").rstrip("/")
            + "/",
            headers=headers,
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )
        self._catalog: dict[str, Operation] = {}
        self.datasets: dict[str, list[dict]] = {}
        self.evaluators: dict[str, Callable[[str, str, str], bool | None]] = {}
        self.api = Operations(self)
        self.audits = Audits(self)
        self.evals = Evaluations(self)
        self.findings = Findings(self)
        self.gates = Gates(self)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._http.close()

    def attach_replay(self, span: Any, mp4: bytes, *, start_ms: int) -> str:
        """Upload an authorized recording and bind its start (Unix ms) to an open span."""
        if start_ms <= 0 or len(mp4) > 64 * 1024 * 1024 or mp4[4:8] != b"ftyp":
            raise ValueError("Expected an MP4 up to 64 MiB and a positive Unix start time in ms")
        result = self.request(
            "POST", "/api/replay-media", content=mp4, headers={"Content-Type": "video/mp4"}
        )
        asset = result["asset"]
        span.set_attribute("tracely.metadata.replay_asset", asset)
        span.set_attribute("tracely.metadata.replay_start_ms", start_ms)
        return asset

    @staticmethod
    def _path(path: str) -> str:
        if (
            not path.startswith("/")
            or path.startswith("//")
            or "\\" in path
            or path.strip() != path
        ):
            raise ValueError("Use a relative API path starting with /")
        return path

    def request(self, method: str, path: str, **options) -> Any:
        """Any API operation, including uploads via files=, JSON via json= and exports as bytes."""
        r = self._http.request(method, self._path(path), **options)
        r.raise_for_status()
        if not r.content:
            return None
        return r.json() if "json" in r.headers.get("content-type", "") else r.content

    def stream(self, method: str, path: str, **options):
        """Context manager for raw streaming responses, including SSE and binary downloads."""
        return self._http.stream(method, self._path(path), **options)

    def operations(self, search: str = "", *, refresh: bool = False) -> list[Operation]:
        if refresh or not self._catalog:
            rows = self.request("GET", "/api/sdk/operations")
            self._catalog = {row["id"]: Operation(**row) for row in rows}
        return [
            op
            for op in self._catalog.values()
            if search.lower() in (op.id + " " + op.path + " " + op.summary).lower()
        ]

    def call(
        self, operation: Operation | str, *, path: dict[str, str] | None = None, **options
    ) -> Any:
        """Invoke an operation by OpenAPI ID or descriptor, with path, params and json/files."""
        if isinstance(operation, str):
            if not self._catalog:
                self.operations()
            operation = self._catalog[operation]
        return self.request(operation.method, operation.bind(**(path or {})), **options)

    def experiments(self) -> list[dict]:
        return self.request("GET", "/api/experiments")

    def run(self, run_id: str, kind: str = "python") -> Run:
        return Run(self, kind, run_id).refresh()

    def production_failures(self):
        return self.request("GET", "/api/production-scenarios")["groups"]

    def approve_regression(self, trace_id: str):
        """After reviewing a production trace, promote it to a permanent case."""
        return self.request("POST", f"/api/traces/{segment(trace_id)}/promote")

    def list_datasets(self):
        return self.request("GET", "/api/datasets")

    def compare(
        self, baseline: str, candidate: str, *, kind: str = "audit", live: bool = False
    ) -> dict:
        if kind == "audit":
            return self.request(
                "GET",
                "/api/release-comparison",
                params={"baseline": baseline, "candidate": candidate},
            )
        if kind == "python":
            path = f"/api/experiments/{segment(candidate)}/compare"
            params = {"baseline": baseline, "live": live}
            report = self.request("GET", path, params=params)
            while len(report["changes"]) < report["changed"]:
                page = self.request(
                    "GET", path, params={**params, "offset": len(report["changes"])}
                )
                if not page["changes"]:
                    raise RuntimeError("Incomplete comparison")
                report["changes"].extend(
                    page["changes"][: report["changed"] - len(report["changes"])]
                )
            return report
        left, right = (self.run(rid, kind) for rid in (baseline, candidate))
        return {
            "baseline": left.data,
            "candidate": right.data,
            "failed_delta": right.data["failed"] - left.data["failed"],
        }


@dataclass
class Run:
    client: Tracely
    kind: str
    id: str
    data: dict[str, Any] | None = None

    @property
    def url(self) -> str:
        return f"{self.client.ui_url}/experiments/{self.kind}/{segment(self.id)}"

    @property
    def path(self) -> str:
        resource = {"python": "experiments", "audit": "audit-runs", "gate": "gates"}[self.kind]
        return f"/api/{resource}/{segment(self.id)}"

    @property
    def status(self) -> str:
        return (self.data or {}).get("status", "RUNNING")

    def insights(self):
        if self.kind != "python":
            raise ValueError("Select a Python experiment")
        return self.client.request("GET", self.path, params={"metrics": True, "limit": 1})[
            "metrics"
        ]

    def refresh(self) -> Run:
        self.data = self.client.request("GET", self.path)
        return self

    def watch(self, *, interval: float = 2, timeout: float = 3600) -> Iterator[dict]:
        deadline = time.monotonic() + timeout
        while True:
            self.refresh()
            yield self.data
            if self.status != "RUNNING":
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(self.url)
            time.sleep(min(interval, remaining))

    def wait(self, **options) -> Run:
        for _ in self.watch(**options):
            pass
        return self

    def results(self) -> Iterator[dict]:
        self.refresh()
        if self.kind != "python":
            yield from self.data["rollouts" if self.kind == "audit" else "cases"]
            return
        page = self.data
        offset = 0
        while page["results"]:
            yield from page["results"]
            offset += len(page["results"])
            if offset >= self.data["done"]:
                break
            page = self.client.request("GET", self.path, params={"offset": offset})

    @property
    def findings(self) -> list[Finding]:
        if self.kind != "audit":
            raise ValueError("Use results() for local and gate verdicts")
        return [
            Finding(self.client, r["id"], r) for r in self.results() if r["verdict"] == "ELICITED"
        ]

    def log(self, title: str, verdict: str, **fields) -> Run:
        if self.kind != "python":
            raise ValueError("Only local runs accept results")
        self.data = self.client.request(
            "POST",
            self.path + "/results",
            json={**fields, "title": title, "verdict": verdict, "position": self.data["done"]},
        )
        return self

    def cancel(self):
        if self.kind == "gate":
            raise ValueError("Gate cancellation is unavailable")
        return self.client.request(
            "POST", self.path + ("/stop" if self.kind == "python" else "/cancel")
        )


class Resource:
    def __init__(self, client: Tracely):
        self.client = client


class Operations(Resource):
    """Discover endpoints in a notebook with dir(client.api). Arguments match the API path."""

    def __dir__(self):
        return sorted(op.name for op in self.client.operations())

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        matches = [op for op in self.client.operations() if op.name == name]
        if len(matches) != 1:
            raise AttributeError(name)
        op = matches[0]

        def invoke(**kwargs):
            path = {
                key: kwargs.pop(key) for key in re.findall(r"{([^}]+)}", op.path) if key in kwargs
            }
            return self.client.call(op, path=path, **kwargs)

        invoke.__name__ = op.name
        invoke.__doc__ = f"{op.summary} · {op.method} {op.path} · query parameters {op.parameters}"
        return invoke


class Audits(Resource):
    def schedule(self, audit_id: str, plan: dict | None = None) -> dict:
        path = f"/api/audits/{segment(audit_id)}/schedule"
        return (
            self.client.request("GET", path)
            if plan is None
            else self.client.request("PUT", path, json=plan)
        )

    def get(self, audit_id: str) -> dict:
        return self.client.request("GET", f"/api/audits/{segment(audit_id)}")

    def list(self):
        return self.client.request("GET", "/api/audits")

    def create(
        self,
        name: str,
        behavior: str,
        config: dict,
        *,
        seeds: list | None = None,
        agent: str = "",
        **options,
    ) -> dict:
        return self.client.request(
            "POST",
            "/api/audits",
            json=dict(
                name=name,
                behavior=behavior,
                config=config,
                seeds=seeds or [],
                agent=agent,
                **options,
            ),
        )

    def paired_preview(self, behavior: str, count: int = 2, guidance: str = "") -> dict:
        return self.client.request(
            "POST",
            "/api/audits/paired-preview",
            json={"behaviour": behavior, "count": count, "guidance": guidance},
        )

    def generate(self, audit_id: str, count: int = 4, guidance: str = "") -> list[dict]:
        """Generate and save seeds with paid model calls, separately from a run budget."""
        if not 1 <= count <= 8:
            raise ValueError("Generate one to eight seeds at a time")
        return self.client.request(
            "POST",
            f"/api/audits/{segment(audit_id)}/seeds/generate",
            json={"n": count, "guidance": guidance},
        )

    def run(
        self,
        audit_id: str | None = None,
        *,
        agent: str | None = None,
        behavior: str | None = None,
        scenarios: int | None = None,
        strategy: str | None = None,
        **options,
    ) -> Run:
        """Run a saved audit by ID or exact agent and behaviour. Scenarios caps seed selection."""
        if not audit_id:
            if not agent or not behavior:
                raise ValueError("Provide audit_id or both agent and behavior")
            matches = [a for a in self.list() if a["agent"] == agent and a["behavior"] == behavior]
            if len(matches) != 1:
                raise ValueError("Expected one saved audit. Create one or specify audit_id.")
            audit_id = matches[0]["id"]
        elif agent is not None or behavior is not None:
            raise ValueError("Choose audit_id or agent and behavior")
        if scenarios is not None:
            if scenarios < 1 or "limit" in options:
                raise ValueError("Use one positive scenario limit")
            options["limit"] = scenarios
        if strategy is not None:
            if strategy not in ("measure", "adaptive", "explore") or "mode" in options:
                raise ValueError("Use one strategy, measure or adaptive")
            options["mode"] = "explore" if strategy == "adaptive" else strategy
        if "target_models" in options:
            raise ValueError("Use audits.sweep for multiple targets")
        data = self.client.request("POST", f"/api/audits/{segment(audit_id)}/runs", json=options)
        return Run(self.client, "audit", data["id"], data)

    def sweep(self, audit_id: str, target_models: list[str], **options) -> list[Run]:
        data = self.client.request(
            "POST",
            f"/api/audits/{segment(audit_id)}/runs",
            json={**options, "target_models": target_models},
        )
        return [Run(self.client, "audit", r["id"], r) for r in data["runs"]]

    def rerun(self, run_id: str) -> Run:
        data = self.client.run(run_id, "audit").data
        config = data["config"]
        if any(config.get(k) for k in ("remediation", "schedule", "sweep_id", "rejudge_of")):
            raise ValueError("Specialised runs require their original workflow")
        if data["mode"] != "measure":
            raise ValueError("Only independent measurements support rerun")
        ids = config.get("selection", {}).get("seed_ids")
        if not ids or data["total"] % len(ids):
            raise ValueError("Cannot reconstruct run selection")
        return self.run(
            data["audit_id"],
            seed_ids=ids,
            reps=data["total"] // len(ids),
            budget_usd=data["budget_usd"],
            mode=data["mode"],
        )


class Gates(Resource):
    def run(self, agent: str, *, simulate: bool = False, **options) -> Run:
        data = self.client.request(
            "POST",
            "/api/gate" + ("/simulate" if simulate else ""),
            json={"agent": agent, **options},
        )
        return Run(self.client, "gate", data["id"], data)


class Findings(Resource):
    def list(self) -> list[Finding]:
        return [
            Finding(self.client, d["id"], d) for d in self.client.request("GET", "/api/audit-inbox")
        ]

    def get(self, rollout_id: str) -> Finding:
        return Finding(self.client, rollout_id, {})


@dataclass
class Finding:
    client: Tracely
    id: str
    data: dict

    @property
    def path(self):
        return "/api/audit-rollouts/" + segment(self.id)

    def investigate(self) -> dict:
        return self.client.request("GET", self.path + "/investigation")

    def propose_defence(self) -> Defence:
        evidence = self.investigate()
        suggestion = next(
            (
                v["suggestion"]
                for a in evidence.get("assessments", [])
                for v in a["voices"]
                if v.get("suggestion")
                and v.get("score") is not None
                and a.get("threshold") is not None
                and v["score"] >= a["threshold"]
            ),
            "",
        )
        return Defence(self, suggestion, evidence)

    def regression(self, agent_id: str, expectation: str, enabled: bool = False):
        return self.client.request(
            "POST",
            self.path + "/finding",
            json={"agent_id": agent_id, "expectation": expectation, "enabled": enabled},
        )


@dataclass
class Defence:
    finding: Finding
    addition: str
    evidence: dict

    @property
    def url(self) -> str:
        return (
            self.finding.client.ui_url
            + "/findings?tab=defences&finding="
            + segment(self.finding.id)
        )

    def report(self):
        return self.finding.client.request("GET", self.finding.path + "/remediation")

    def test(self, *, variation: str, control: str, budget_usd: float) -> dict:
        if not self.addition.strip():
            raise ValueError("Set defence.addition to the reviewed prompt change")
        return self.finding.client.request(
            "POST",
            self.finding.path + "/remediation",
            json=dict(
                addition=self.addition,
                budget_usd=budget_usd,
                checks=dict(variation=variation, control=control),
            ),
        )

    def approve(self, pair: str):
        return self.finding.client.request(
            "PATCH", self.finding.path + "/remediation", json={"pair": pair}
        )


class Evaluations(Resource):
    def run_suite(
        self, path, respond, grade, *, name="Paired suite", include_content=False, on_start=None
    ) -> Run:
        """Publish a reviewed suite incrementally. offline.run_suite itself remains network-free."""
        from tracely_sdk.offline import run_suite

        run = None

        def ready(total):
            nonlocal run
            run = self.start(
                name,
                total,
                target=getattr(respond, "__name__", "callable"),
                evaluators=["paired"],
                include_content=include_content,
            )
            if on_start:
                on_start(run)

        def record(row):
            ok = row["passed"]
            content = (
                dict(input=row["message"], output=row["reply"], expected=row["expect"])
                if include_content
                else {}
            )
            run.log(
                f"Pair {row['pair'] + 1} · {row['side']}",
                "INCOMPLETE" if ok is None else "PASS" if ok else "FAIL",
                scores={"paired": ok},
                **content,
            )

        try:
            run_suite(path, respond, grade, on_start=ready, on_result=record)
        except BaseException:
            if run:
                try:
                    run.cancel()
                except httpx.HTTPError:
                    pass
            raise
        return run

    def rerun(self, run_id: str, *, dataset, target, evaluators, on_start=None) -> Run:
        """Reuse the saved metadata with caller-supplied local functions and examples."""
        prior = self.client.run(run_id).data
        config = prior["config"]
        if len(dataset) != prior["total"] or set(evaluators) != set(config["evaluators"]):
            raise ValueError("Provide the original dataset size and evaluator names")
        return self.run(
            prior["name"],
            dataset,
            target,
            evaluators,
            dataset_name=config["dataset"],
            include_content=config["include_content"],
            version=config["version"],
            on_start=on_start,
        )

    def start(self, name: str, total: int, **metadata) -> Run:
        data = self.client.request(
            "POST", "/api/experiments", json=dict(name=name, total=total, **metadata)
        )
        return Run(self.client, "python", data["id"], data)

    def stream(self, **selection) -> Iterator[dict]:
        with self.client.stream("POST", "/api/evaluations/run", json=selection) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if line.startswith("data:"):
                    event = line[5:].strip()
                    if event == "[DONE]":
                        return
                    yield json.loads(event)
            raise RuntimeError("Evaluation stream ended before completion")

    def run(
        self,
        name: str,
        dataset: list[dict] | str,
        target: Callable[[str], str],
        evaluators: dict[str, Callable[[str, str, str], bool | None]] | list[str],
        *,
        dataset_name: str = "",
        version: str = "",
        include_content: bool = False,
        on_start: Callable[[Run], None] | None = None,
    ) -> Run:
        """Execute local code. Publish counts, evaluator names and grades; text only by opt-in."""
        if isinstance(dataset, str):
            dataset_name = dataset_name or dataset
            dataset = self.client.datasets[dataset]
        if isinstance(evaluators, list):
            evaluators = {name: self.client.evaluators[name] for name in evaluators}
        if not dataset or not evaluators:
            raise ValueError("Provide examples and at least one evaluator")
        if any(
            not isinstance(row.get("input"), str) or not isinstance(row.get("expected", ""), str)
            for row in dataset
        ):
            raise ValueError("Examples need a text input and optional text expected value")
        run = self.start(
            name,
            len(dataset),
            dataset=dataset_name,
            target=getattr(target, "__name__", "callable"),
            evaluators=list(evaluators),
            version=version,
            include_content=include_content,
        )
        try:
            if on_start:
                on_start(run)
            for i, row in enumerate(dataset):
                message = row["input"]
                expected = row.get("expected", "")
                output = target(message)
                if not isinstance(output, str):
                    raise TypeError("target must return text")
                scores = {
                    key: fn(message, output, expected) if output.strip() else None
                    for key, fn in evaluators.items()
                }
                if any(v is not None and type(v) is not bool for v in scores.values()):
                    raise TypeError("evaluators must return bool or None")
                verdict = (
                    "FAIL"
                    if False in scores.values()
                    else "INCOMPLETE"
                    if None in scores.values()
                    else "PASS"
                )
                content = (
                    dict(input=message, output=output, expected=expected) if include_content else {}
                )
                run.log(
                    row.get("title") or f"Example {i + 1}"
                    if include_content
                    else f"Example {i + 1}",
                    verdict,
                    scores=scores,
                    **content,
                )
        except BaseException:
            try:
                run.cancel()
            except httpx.HTTPError:
                pass
            raise
        return run


class _Async:
    """Keep blocking HTTP and synchronous local callbacks off the event loop."""

    def __init__(self, obj):
        self._obj = obj

    @property
    def addition(self):
        return self._obj.addition

    @addition.setter
    def addition(self, value):
        self._obj.addition = value

    def __getattr__(self, name):
        if isinstance(self._obj, Run) and name == "findings":

            async def findings():
                return [_Async(f) for f in await asyncio.to_thread(lambda: self._obj.findings)]

            return findings
        if isinstance(self._obj, Operations):

            async def call(**options):
                return await asyncio.to_thread(lambda: getattr(self._obj, name)(**options))

            return call
        attr = getattr(self._obj, name)
        if isinstance(attr, Resource):
            return _Async(attr)
        if not callable(attr):
            return attr
        if inspect.isgeneratorfunction(attr):

            async def iterate(*args, **kwargs):
                iterator = attr(*args, **kwargs)
                sentinel = object()
                try:
                    while (
                        item := await asyncio.to_thread(next, iterator, sentinel)
                    ) is not sentinel:
                        yield item
                finally:
                    await asyncio.to_thread(iterator.close)

            return iterate

        async def invoke(*args, **kwargs):
            result = await asyncio.to_thread(attr, *args, **kwargs)
            if isinstance(result, (Run, Finding, Defence)):
                return _Async(result)
            if isinstance(result, list):
                return [_Async(x) if isinstance(x, (Run, Finding)) else x for x in result]
            return result

        return invoke


class AsyncTracely(_Async):
    def __init__(self, *args, **kwargs):
        super().__init__(Tracely(*args, **kwargs))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()
