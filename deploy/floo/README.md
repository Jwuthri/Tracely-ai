# Deploy Tracely to Floo

[Floo](https://getfloo.com) lets you create secure internal applications with your agent: it runs
apps in production with managed Postgres, sign-in, scheduled jobs, file storage, secrets and logs,
all managed through its MCP server and API. This guide puts Tracely's three app services on Floo
and uses Floo's managed Postgres as the registry database.

> **Scope, honestly:** Tracely also needs ClickHouse, Redis and MinIO (or another S3 store).
> Floo does not replace those in this guide. Run them on a host you control (the repo's
> `docker-compose.yml` services work) and point the variables in
> [`.env.floo.example`](./.env.floo.example) at them, the same way the Railway guide keeps its
> dependency services separate from the app services. If you set `SPAN_STORE=postgres`, follow the
> migration note in the Railway env example before switching a live deployment.

```
                 ┌──────────────────── Floo ────────────────────┐
  SDK / CI  ───▶ │  backend (public)                              │
  browser   ───▶ │  frontend (public)                             │
                 │  worker (private, Celery + beat)               │
                 │     │                                          │
                 │   Postgres (Floo managed, pgvector)            │
                 └─────┼──────────────────────────────────────────┘
                       ▼
              ClickHouse · Redis · MinIO/S3 (external, private where possible)
```

| Service | Source | Public? | Notes |
|---|---|---|---|
| **Postgres** | Floo managed Postgres | no | registry DB; enable the `vector` extension (migration `0005` runs `CREATE EXTENSION`) |
| **backend** | this repo, `Dockerfile.backend` | **yes** | FastAPI; public domain = the OTLP ingest endpoint for SDK/CI |
| **worker** | this repo, `Dockerfile.backend` | no | Celery worker (scoring + failure intelligence); single replica carrying `--beat`, as on Railway |
| **frontend** | this repo, `frontend/Dockerfile.railway` | **yes** | Next.js UI; proxies to the backend, the browser never calls it directly |

## 1. Connect your agent to Floo

Add Floo's remote MCP server to your agent and authenticate with your Floo API key:

- Server: `https://api.getfloo.com/mcp` (Streamable HTTP)
- Auth: OAuth, or `Authorization: Bearer $FLOO_KEY` (see https://getfloo.com/docs/guides/mcp)

Ask the agent to create one Floo project for Tracely with a managed Postgres database and the
three apps in the table above. Keep the worker private; give the backend and frontend public
domains.

## 2. Configure the app services

Use the same commands the Railway config-as-code files use:

- **backend** — build from `Dockerfile.backend`. Before the first deploy, run the idempotent
  pre-deploy chain from `deploy/railway/backend.json`, wrapped in `sh -c "…"`:

  ```
  python -m tracely.infrastructure.clickhouse.migrations && (cd backend && alembic upgrade head) && python -m tracely.services.seeding_service && python -c 'import tracely.infrastructure.blob.s3 as s; s.ensure_bucket()'
  ```

  Start: `sh -c "exec uvicorn tracely.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"`,
  healthcheck `/health`.
- **worker** — build from `Dockerfile.backend`. Start:
  `sh -c "exec celery -A tracely_workers.worker worker --pool=${CELERY_POOL:-solo} --concurrency=${CELERY_CONCURRENCY:-1} --loglevel=info"`.
  Keep one replica so its beat scheduler fires exactly once (see `guides/DEPLOY.md` §3).
- **frontend** — build from `frontend/Dockerfile.railway`. Start:
  `pnpm exec next start -H :: -p $PORT`, healthcheck `/api/health`.

## 3. Set environment variables

Copy from [`.env.floo.example`](./.env.floo.example). The shared block (Postgres, ClickHouse,
Redis, S3, auth) goes on **both** `backend` and `worker` as Floo secrets/env vars; then add the
per-service extras.

Must-set by hand:

- **`SESSION_SECRET`** and **`SECRETS_ENCRYPTION_KEY`** on backend+worker (same value on both) —
  `openssl rand -hex 32` each. Without the second, workspaces can't save their OpenRouter key.
- **`AUTH_MODE`** (backend+worker) and **`NEXT_PUBLIC_AUTH_MODE`** (frontend) — keep them equal
  (`local` for self-host). `NEXT_PUBLIC_*` values are inlined at build time, so set them before
  building the frontend.

Build `DATABASE_URL` and `ALEMBIC_DATABASE_URL` from the connection details of the Floo managed
Postgres database, using the `postgresql+asyncpg://` and `postgresql+psycopg://` forms shown in
the example file.

## 4. Deploy and verify

Deploy the backend first (its pre-deploy chain creates the schema), then the worker and frontend.
Then follow the production runbook in [`guides/DEPLOY.md`](../../guides/DEPLOY.md), especially the
refuse-to-boot guards (§1) and the post-deploy verification (§7):

- **Self-host (`local`)**: open the frontend's public domain → **Create your workspace** → you're
  the OWNER. Your ingest key is under **Settings → API keys**.
- **Point the SDK/CI at the backend's public domain** for trace ingest:

  ```python
  tracely.init(endpoint="https://<backend-public-domain>", api_key="<ingest-key>")
  ```

- **Update your clients' key.** The published `tracely_dev_key` is refused once login is on. Use the
  workspace's own key from **Settings → API keys**.
- **Backups:** enable scheduled backups for the Floo Postgres database, and snapshot ClickHouse
  and version the S3 bucket on their own hosts (see `guides/DEPLOY.md` §4).
