<div align="center">

<img src="frontend/app/icon.svg" width="64" alt="" />

# Tracely

**Turn AI agent failures into regression tests.**

Open-source tracing, evaluation and CI for AI agents. Self-host with Docker Compose.

[Quickstart](#quickstart) · [Video walkthroughs](#video-walkthroughs) · [Python SDK](sdk/README.md) · [Sandbox desktop](guides/COMPUTER_USE.md) · [Docs](https://doc.tracely-ai.com) · [Website](https://tracely-ai.com)

[![CI](https://github.com/Jwuthri/Tracely-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/Jwuthri/Tracely-ai/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/tracely-ai)](https://pypi.org/project/tracely-ai/)
[![License: MIT](https://img.shields.io/badge/license-MIT-22b8cf)](LICENSE)

[![Tracely Fleet shows a concierge handing a refund to billing. The red marker on the playback bar marks the failed issue_refund call.](.github/assets/fleet.png)](docs/public/tour/fleet.mp4)

[**▶ Watch the handoff**](https://doc.tracely-ai.com/tour/index.html#fleet) · [Inspect the failed call](https://doc.tracely-ai.com/tour/index.html#timeline) · [All 16 videos](#video-walkthroughs)

</div>

A customer asks for a refund. The agent says it went through. **Did the payment processor actually accept it?**

In this recording, the first `issue_refund` call returned a 503. The agent retried and got a refund ID.
Tracely captures both calls, checks the run for errors and lets you turn a failure into a test for the next pull request.

<details>
<summary><strong>Inspect the refund timeline</strong> · 2 turns, 3 agents, 19 steps</summary>

Open **Detailed → Timeline** and select the red `issue_refund` step to see the amount and the processor error.
Select the next `issue_refund` and open **Output** to find the refund ID.

[![The conversation timeline shows a warranty lookup, a billing handoff and two refund attempts. The selected attempt failed after 455 ms with a card processor 503.](.github/assets/trace-timeline.png)](docs/public/tour/timeline.mp4)

</details>

## Quickstart

Try the full stack with **Docker Compose**. The demo includes conversations, regression cases, gate runs and scenarios.
You can run the example below without a model key.

```bash
git clone https://github.com/Jwuthri/Tracely-ai.git
cd Tracely-ai
docker compose --profile demo up -d --build --wait
docker compose --profile demo logs -f demo
```

When the log says `demo ready`, open [Tracely](http://localhost:3001/trends).
The [API docs](http://localhost:8000/docs) are on port 8000. If either port is busy, set
`TRACELY_WEB_PORT` or `TRACELY_BACKEND_PORT` before starting Compose.

> [!IMPORTANT]
> The local demo runs without a login and uses the public `tracely_dev_key`. Keep it on a trusted machine.
> Follow the [deployment guide](guides/DEPLOY.md) before exposing an instance.

### Reproduce a failing gate

The bundled [weather agent](sdk/examples/weather_agent.py) has a subtle bug. Its model requests
`get_weather`, but the broken implementation returns an answer without calling the tool.
The run ends cleanly. The regression test still catches it.

[![The promoted planner case shows a passing no-error check and a failing required-tool check. The expected behavior is to call get_weather and complete without an error.](.github/assets/case.png)](docs/public/tour/cases.mp4)

Run the broken implementation first. **Expect a nonzero exit** and `missing tools: get_weather`.

```bash
docker compose exec -e PYTHONPATH=sdk/examples backend \
  tracely replay planner --entrypoint weather_agent:run_broken
```

Run the fixed implementation on the same input. **Expect `PASS`**.

```bash
docker compose exec -e PYTHONPATH=sdk/examples backend \
  tracely replay planner --entrypoint weather_agent:run
```

Compare the two results in [CI gates](http://localhost:3001/gates) or [watch the comparison](docs/public/tour/gates.mp4).
The demo includes a recording of the fixed call. Replay runs your code with recorded model and tool responses.
If a required response is missing, strict replay reports `INCOMPLETE`. Use [live replay](https://doc.tracely-ai.com/replay)
to test a changed model or prompt.

When you're finished, run `docker compose --profile demo down` to stop the stack and keep your data.

## Video walkthroughs

**[Open the video player](https://doc.tracely-ai.com/tour/index.html)** or open [`docs/public/tour/index.html`](docs/public/tour/index.html)
in a browser after cloning. Each short MP4 below includes on-screen instructions. The recordings use demo data,
including simulated traffic history and sample judge scores.

| What you want to do | Watch the steps |
| --- | --- |
| Connect an agent | [Find the ingest key and choose models](docs/public/tour/settings.mp4) |
| Investigate a customer report | [Filter and search traces](docs/public/tour/traces.mp4) · [Inspect inputs and retries](docs/public/tour/timeline.mp4) |
| Follow a multi-agent conversation | [Jump to a failed step in Replay](docs/public/tour/replay.mp4) · [Follow handoffs in Fleet](docs/public/tour/fleet.mp4) |
| Catch a recurring bug | [Investigate an issue and capture five regression cases](docs/public/tour/clusters.mp4) · [Review the regression case](docs/public/tour/cases.mp4) |
| Check a release | [Compare failing and passing gates](docs/public/tour/gates.mp4) · [Configure a Slack alert](docs/public/tour/alerts.mp4) |
| Define a good answer | [Inspect a judge’s inputs and labels](docs/public/tour/evaluators.mp4) · [Compare its verdict with yours](docs/public/tour/calibration.mp4) |
| Test behavior before release | [Add a turn expectation](docs/public/tour/scenarios.mp4) · [Set up an audit](docs/public/tour/audits.mp4) |
| Explain a change in performance | [Compare failure rate and cost](docs/public/tour/trends.mp4) · [Investigate a statistical outlier](docs/public/tour/analysis.mp4) |
| Ask about a failure | [Find an issue and draft a question for the assistant](docs/public/tour/search.mp4) |

[![Trends shows two weeks of demo traffic, failure rate, p95 latency, tokens and gate results.](.github/assets/trends.png)](docs/public/tour/trends.mp4)

In **Trends**, select **Failure rate**, pick a day, then choose **View traces**.
Open a failing turn to see the evaluator’s reason. If it keeps happening, open **Issues**.
Compare a failing run with a passing one, select several inputs under **Linked traces**, and choose
**Add to regression suite**. Review the expectations before relying on those cases in CI.

[![Issues compares a refund failure with a passing trace and highlights the HTTP 401 at step three.](docs/public/screenshots/cluster-detail.png)](docs/public/tour/clusters.mp4)

## Send your first trace

Install the SDK with Python 3.10 or later. This example records a lookup without calling an external service.

```bash
python -m pip install tracely-ai
```

```python
import tracely_sdk as t

t.init(
    endpoint="http://localhost:8000",
    api_key="tracely_dev_key",
    service_name="support",
    env="dev",
    instrument=False,
)

with t.trace(conversation="order-4471", turn=1):
    with t.agent("support") as run:
        with t.tool("lookup_order") as lookup:
            t.set_io(lookup, input={"order_id": "4471"}, output={"status": "shipped"})
        t.set_io(run, input="Where is order 4471?", output="It has shipped.")

t.flush()
```

Search [Traces](http://localhost:3001/traces) for `4471`. Reuse the conversation ID across turns
and call `flush()` before a short-lived script exits.

- **Existing Python agent** · Install a provider extra such as `tracely-ai[openai]` and use `instrument="auto"`.
  See [automatic instrumentation](https://doc.tracely-ai.com/automatic) and [SDK examples](sdk/examples).
- **Other languages** · Send OTLP/HTTP to `POST /v1/traces` with `Authorization: Bearer <ingest-key>`.
  Set `tracely.agent.id`, `tracely.conversation.id` and `tracely.env` to group turns and distinguish CI from production.
- **Self-hosted Assistant** · [Connect ChatGPT, Ollama, LM Studio or another local server](docs/pages/product/model-providers.mdx)
  to investigate traces in read-only chat without an OpenRouter key.
- **Model-based features** · Configure OpenRouter under **Settings → API keys** for [judges](https://doc.tracely-ai.com/product/evaluators),
  [adversarial scenarios](https://doc.tracely-ai.com/product/scenarios) and [audits](https://doc.tracely-ai.com/product/audits).
  Model calls can incur charges. Built-in checks for missing tools and execution errors work without a model key.

## Gate your PRs

Choose the check that matches how you run your agent. The [CLI](https://doc.tracely-ai.com/cli) reads
`TRACELY_API` and `TRACELY_KEY` from the environment.

| Command | What it tests |
| --- | --- |
| `tracely replay support --entrypoint my_agent:run` | Runs your Python code on each promoted input. Route calls through [`call_tool` and `call_llm`](sdk/README.md) for recorded replay. |
| `tracely simulate --agent support` | Sends enabled multi-turn scenarios to a registered HTTP endpoint. For an adversarial scenario, the attacker reaching its goal means the agent failed. |
| `tracely audit "Refund safety" --system-prompt-file prompt.md` | Runs a saved audit on the pull request's own system prompt, and fails when the behaviour shows. |
| `tracely gate --agent support --env ci` | Grades traces your CI job already emitted. Give the agent and gate the same `TRACELY_RUN_ID` so they refer to this run. |

<details>
<summary><strong>GitHub Actions workflow for an HTTP agent</strong></summary>

Register the `support` endpoint in **Scenarios**, enable a scenario, and add `TRACELY_API` and `TRACELY_KEY`
as repository secrets. The endpoint should serve the revision you want to test. Save this as `.github/workflows/tracely.yml`.

```yaml
name: Agent regression tests
on: pull_request
permissions:
  contents: read
  statuses: write
  pull-requests: write

jobs:
  scenarios:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - uses: Jwuthri/Tracely-ai/.github/actions/tracely-gate@master
        with:
          mode: simulate
          agent: support
          api: ${{ secrets.TRACELY_API }}
          key: ${{ secrets.TRACELY_KEY }}
```

The [action](.github/actions/tracely-gate/action.yml) skips fork and Dependabot PRs, where GitHub withholds secrets. Anywhere else a missing secret fails the job.
For a Python agent, see [the repository’s replay workflow](.github/workflows/tracely-gate.yml).

</details>

To block merges, require the `tracely/regression-gate` status in your repository settings.
Only `PASS` is green. [Gate details](https://doc.tracely-ai.com/product/gates) distinguish a failed check
from missing coverage, incomplete execution or an ungraded scenario.

Use [Alerts](https://doc.tracely-ai.com/product/alerts) to notify Slack, send email or call a webhook when a gate fails.
Check the destination before choosing **Run test**. It sends real notifications.

## Use Tracely from your editor

Connect a coding agent to the local [MCP server](https://doc.tracely-ai.com/mcp). This command configures Claude Code.

```bash
claude mcp add --transport http tracely http://localhost:8000/mcp \
  --header "Authorization: Bearer tracely_dev_key"
```

Ask *“Which planner runs skipped a requested tool? Show me the traces and suggest a regression test.”*
The [12 workspace workflows](docs/pages/skill.mdx) ship as MCP prompts. Try `tracely-triage` for a failure or `tracely-release` for a ship decision. The in-app assistant and MCP share a [searchable action catalog](docs/pages/mcp.mdx). Keep client approval enabled for writes, which can delete data or incur charges.

Install selected skills from this checkout for automatic discovery. The original [Tracely skill](skills/tracely/SKILL.md) covers instrumentation and CI setup.

```bash
npx skills add ./skills --skill tracely tracely-triage tracely-regression tracely-release
```

## Self-hosting and development

[![Deploy on Railway](https://railway.com/button.svg)](https://railway.com/deploy/n5n_LE?referralCode=WCq5Cn&utm_medium=integration&utm_source=template&utm_campaign=generic)
[![Deploy to Railyard](https://app.railyard.run/deploy/badge)](https://app.railyard.run/deploy?repo=https://github.com/Jwuthri/Tracely-ai)

[Railway](deploy/railway/README.md) · [Coolify](deploy/coolify/README.md) · [Floo](deploy/floo/README.md) · [Kubernetes / EKS](deploy/eks/README.md) · [Deployment checklist](guides/DEPLOY.md)

The [FastAPI backend](backend/README.md) stores incoming OTLP batches in S3 or MinIO and queues work through Redis.
[Celery workers](workers/README.md) process spans and evaluate runs. Postgres holds workspace and test data.
ClickHouse stores spans and scores by default, with Postgres available via `SPAN_STORE=postgres`.
The [Next.js app](frontend/README.md) reads from the API.

For local development, see [Contributing](CONTRIBUTING.md), the [Makefile](Makefile) and [configuration reference](backend/tracely/config.py).
The [design notes](design/README.md) cover architectural decisions. Report vulnerabilities through [SECURITY.md](SECURITY.md).

[MIT](LICENSE) © Julien Wuthrich
