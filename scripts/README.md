# `scripts/` — dev & demo helpers

Small standalone scripts for exercising a running stack. Both read `TRACELY_API` (default `http://localhost:8000`) and `TRACELY_KEY` (default `tracely_dev_key`).

## `send_test_trace.py` — raw-OTLP sample sender

Posts a hand-built multi-span OTLP trace (**agent → llm → tool**) straight at `/v1/traces` — no SDK involved. It's the quickest way to prove the ingestion path end-to-end and to seed demo data with known failure shapes.

```bash
uv run python scripts/send_test_trace.py        # a failing run
make send-trace                                  # same, via the Makefile
```

Environment flags select the variant / environment (so you can seed a realistic mix):

| Var | Effect |
|---|---|
| _(none)_ | a failing run (tool error) |
| `FIXED=1` | the healthy/fixed version |
| `SILENT=1` | a silent failure (model "called" a tool that never ran → tool-consistency FAIL) |
| `HALLUCINATE=1` | an answer that contradicts the tool result (→ LLM-judge FAIL) |
| `RANDOM=1` | sample a question and a timestamp within the last three days |
| `TRACELY_FRESH=0` | reuse deterministic fixture IDs for nonrandom runs. By default each send gets its own trace and session |
| `ENV=ci` | emit with `tracely.env=ci` (for gating demos) |

```bash
# seed a spread of failures, then hit "Analyze failures" in the UI:
make demo-failures        # loops send_test_trace.py with RANDOM/SILENT/HALLUCINATE
```

For richer, agent-shaped demo data (multi-turn, multi-agent, thinking, multimodal, structured output) use the SDK seeder instead: [`sdk/examples/seed_conversations.py`](../sdk/examples/seed_conversations.py).

## `demo_fleet.py` — one cinematic conversation for the Fleet view

Sends a 2-turn, 3-agent conversation **through the SDK** (not raw OTLP) using every span type
the `/fleet` office renders: `thinking` (thought cloud), `skill` (read at the library),
`delegate` (walk to the callee's desk + speech bubble), action tools at the tool wall, a
knowledge tool at the library, and one failing tool (the red `!`). Prints the thread id — open
`/sessions/<thread>/fleet`.

```bash
uv run python scripts/demo_fleet.py
```

## `seed_demo.py` — the whole-product seeder (one command)

New workspaces run this script in the background when `SEED_NEW_WORKSPACES` is enabled. The same script powers **Settings → Data → Seed demo data**.

1. **Traces and Trends** — `seed_history.py` sends 72 synthetic conversations across 18 primary agents, spread over the last seven days. The 127 traces include specialist handoffs, retrieval, chart images, file references, voice transcripts, structured responses, tool errors and retries. `seed_media.py` adds one agent run each for image, computer use, video and voice. The 14 existing SDK conversations then show longer workflows and failure cases.
2. **Failure clusters** — request a rebuild when the workspace has the required configuration.
3. **Cases and gates** — promote failed traces and run the regression walkthrough.
4. **Scenarios** — import a conversation and add an adversarial probe.

```bash
make demo                                              # local dev (backend + worker already up)
docker compose --profile demo up -d --build --wait     # Docker: the `demo` compose profile runs exactly this
docker compose exec backend python scripts/seed_demo.py   # seed an already-running stack
```

All trace sources skip workspaces that already have traces. Running with `--force` adds another sample set with fresh IDs and repeats the other phases. Sample traces count toward the trace quota. They carry `tracely.sample=true` so they stay separate from customer activation milestones.

To add examples, edit `sample_dialogues.py`. Run `uv run pytest -q scripts/test_seed_history.py` to verify timing, grouping, sample tags and the decoded OTLP spans offline.

## `seed_media.py` — image, computer use, video and voice

Four agent runs carrying real media, with no model calls. The files are synthetic and live in `sample_media/`.

| Agent | What to look at |
|---|---|
| `expense-auditor` | A receipt photo comes in, an annotated copy goes back out |
| `booking-operator` | Eight `computer` actions with a screenshot each, and an MP4 in **Session replay** |
| `dock-monitor` | A camera clip in **Session replay**, with the agent's frame checks at the matching second |
| `delivery-line` | A two-turn phone call with playable caller and agent audio |

```bash
make seed-media        # adds a fresh set on every run
```

## `tracely_gate.py` — deprecated shim

The CI gate now lives in the SDK as the `tracely` CLI. This file just forwards `python scripts/tracely_gate.py <agent>` → `tracely gate --agent <agent>` so old callers keep working.

```bash
pip install ./sdk          # provides the `tracely` CLI
tracely gate <agent>       # new, canonical usage  (see sdk/README.md + .github/actions/tracely-gate)
```

## Why these exist

- **A raw protobuf sender** (no SDK) proves the OTLP endpoint accepts standard OpenTelemetry traffic from anything, and gives deterministic, labelled failure shapes for the clustering/eval demos.
- **The gate moved to the SDK** so it ships as an installable, GitHub-aware CLI usable from any CI; the shim is kept only for backward compatibility.

## `storage_report.py` — what is stored, where, and whose it is

Read-only inventory across the three stores that hold customer bytes: ClickHouse (`events`,
`scores`, **and** ClickHouse's own `system.*` telemetry), object storage (raw OTLP bodies,
regression fixtures, chat attachments), and the Postgres registry that says which workspace,
organization and people each project id belongs to.

```bash
railway ssh -s api "python scripts/storage_report.py"   # everything — PG and MinIO are internal
uv run python scripts/storage_report.py                 # locally, against `make infra-up`
```

Point it anywhere with the app's own env vars (TLS turns on for any non-local host):

```bash
CLICKHOUSE_HOST=clickhouse-production-xxxx.up.railway.app CLICKHOUSE_USER=… \
CLICKHOUSE_PASSWORD=… uv run python scripts/storage_report.py
```

Each store is optional — whatever the process can't reach is reported as unreachable and the
rest still prints, so the same script works from a laptop and from inside the deployment.

What it is for, beyond a row count:

| Line to look for | What it means |
|---|---|
| `⚠ system.* logs hold …` | ClickHouse's own telemetry has no TTL by default and will dwarf your traces. The report ends with the `ALTER TABLE system.… MODIFY TTL` statements that cap it. |
| `masked` in *stored vs visible* | Rows a lightweight DELETE hid but no merge has dropped. Still on disk; `OPTIMIZE TABLE events FINAL` reclaims them. |
| `⚠ NOT IN THE REGISTRY` | A project id holding bytes that no longer exists in Postgres — a deleted workspace whose data outlived it. Nothing in the product can reach it and nothing will clean it up. |
| *What a retention sweep would delete* | What `tracely.enforce_retention` (and the table TTL) would take right now. |
