# Deploy Tracely to Railway

[![Deploy on Railway](https://railway.com/button.svg)](https://railway.com/deploy/n5n_LE?referralCode=WCq5Cn&utm_medium=integration&utm_source=template&utm_campaign=generic)

**That button is the fast path** — it provisions all seven services below, pre-wired. Set
`SESSION_SECRET` and `SECRETS_ENCRYPTION_KEY` when Railway prompts (`openssl rand -hex 32` each),
deploy, then open the frontend's domain and create your workspace. Skip to [§5 Post-deploy](#5-post-deploy).

The rest of this document is the **manual** path: how the stack is wired, so you can build it
service by service, adapt it to another host, or debug a deploy that misbehaved.

---

A pre-defined deployment for the whole Tracely stack. Four stateful dependencies come from Railway's
one-click templates; the three app services (backend API, Celery worker, Next.js frontend) deploy from
this repo using the config files in this directory.

```
                 ┌──────────────────── Railway project ────────────────────┐
  SDK / CI  ───▶ │  backend (public)  ──┐                                   │
  (OTLP)         │  frontend (public) ──┤  private network (*.railway.internal, IPv6/IPv4)
  browser   ───▶ │  worker (private)  ──┤                                   │
                 │     │  │  │  │       ▼                                    │
                 │   Postgres(pgvector) · ClickHouse · Redis · MinIO  (templates, private + volumes)
                 └─────────────────────────────────────────────────────────┘
```

| Service | Source | Public? | Notes |
|---|---|---|---|
| **Postgres** | pgvector template | no | registry DB; needs the `vector` extension (migration `0005` runs `CREATE EXTENSION`) |
| **ClickHouse** | ClickHouse template | no | events/scores; HTTP on 8123; template binds IPv6 |
| **Redis** | Redis template/plugin | no | Celery broker + result backend |
| **MinIO** | MinIO template | no | S3 blob store (raw OTLP = source of truth); bucket auto-created by backend pre-deploy |
| **backend** | this repo, `Dockerfile.backend` | **yes** | FastAPI; public domain = the OTLP ingest endpoint for SDK/CI |
| **worker** | this repo, `Dockerfile.backend` | no | Celery worker (scoring + failure intelligence) |
| **frontend** | this repo, `frontend/Dockerfile.railway` | **yes** | Next.js UI; proxies to the backend over the private network |

---

## 1. Create the project + the four dependency services

In a new Railway project, add each from the template gallery (**New → Database/Template**):

- **Postgres + pgvector** — https://railway.com/deploy/postgres-with-pgvector-engine  (rename the service to `Postgres`)
- **ClickHouse** — https://railway.com/deploy/clickhouse-server  (rename to `ClickHouse`)
- **Redis** — Railway built-in (**New → Database → Redis**)
- **MinIO** — https://railway.com/deploy/minio-object-storage  (rename to `MinIO`)

Each provisions a persistent **volume** automatically. Keep them all private (no public domain).

## 2. Create the three app services from this repo

For **each** of `backend`, `worker`, `frontend`: **New → GitHub Repo →** select this repo, then in the
service's **Settings**:

- **backend** — Config-as-code path: `deploy/railway/backend.json`
- **worker** — Config-as-code path: `deploy/railway/worker.json`
- **frontend** — Config-as-code path: `deploy/railway/frontend.json`

(The Dockerfile path, start command, healthcheck, and the backend's migration pre-deploy command all
come from those files — see [`config-as-code`](https://docs.railway.com/reference/config-as-code). The
config path is absolute from the repo root and does **not** follow any "Root Directory" setting, so
leave Root Directory empty — all three build from the repo root.)

Give **backend** and **frontend** a public domain (**Settings → Networking → Generate Domain**). Leave
**worker** private.

## 3. Set environment variables

Copy from [`.env.railway.example`](./.env.railway.example). The shared block (Postgres/ClickHouse/
Redis/MinIO/auth) goes on **both** `backend` and `worker` — easiest via **Project → Shared Variables**,
then reference `${{shared.NAME}}`. Then the per-service extras.

Must-set by hand:
- **`SESSION_SECRET`** on backend+worker (for `AUTH_MODE=local`) — `openssl rand -hex 32`.
- **`SECRETS_ENCRYPTION_KEY`** on backend+worker (same value on both) — `openssl rand -hex 32`.
  Without it, workspaces can't save their OpenRouter key (no LLM judges) and scenario endpoints
  can't store a bearer token; the forms refuse rather than persisting plaintext.
- **`AUTH_MODE`** (backend+worker) and **`NEXT_PUBLIC_AUTH_MODE`** (frontend) — keep them equal
  (`local` for self-host, `clerk` for hosted SaaS, `dev` to run open with no login).
- For the frontend, also add `NEXT_PUBLIC_AUTH_MODE` (and any `NEXT_PUBLIC_CLERK_*`) as **Build**
  variables — they're inlined into the client bundle at `next build` time.

## 4. Deploy

Railway builds and deploys on push. On the **backend**, the `preDeployCommand` runs before traffic
cuts over:

```
ClickHouse DDL  →  alembic upgrade head  →  seed default project/key  →  ensure S3 bucket
```

All four steps are idempotent. On the very first deploy the `worker` may restart a few times until the
backend finishes creating the schema — that's expected and self-heals.

The chain **must** be wrapped in `sh -c "…"` (as must the `startCommand`). Railway execs these
commands directly, not through a shell: unwrapped, `a && b` runs only `a`, with `&&` and `b` passed to
it as ignored argv — so the deploy goes green while migrations silently never run.

A pre-deploy command **is never retried** — if it exits non-zero the deploy stops — and its container
gets the private network only *after* a short initialization, so an instant connection can see
`Failed to resolve 'clickhouse.railway.internal' ([Errno -2] Name or service not known)`. The first
step therefore waits for ClickHouse (up to `WAIT_SECONDS` in
`backend/tracely/infrastructure/clickhouse/migrations.py`, backing off 1→8s) before running DDL; once
the mesh is up, alembic/seeding/S3 resolve too. If it still gives up after that, the message names the
host it tried — check the ClickHouse service is actually running and that `CLICKHOUSE_HOST` resolves
to its `RAILWAY_PRIVATE_DOMAIN` (HTTP port 8123, not the 9000 native port), then redeploy.

## 5. Post-deploy

- **Self-host (`local`)**: open `https://<frontend-public-domain>` → **Create your workspace** → you're
  the OWNER. Invite teammates from **Settings → Team**. Your ingest key is under **Settings → API keys**.
- **Point the SDK/CI at the backend's public domain** for trace ingest:
  ```python
  tracely.init(endpoint="https://<backend-public-domain>", api_key="<ingest-key>")
  ```
- **Hosted (`clerk`)**: set `CLERK_ISSUER` (backend) + `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`/
  `CLERK_SECRET_KEY` (frontend, publishable also as a Build var). Configure Clerk sign-in/up URLs to
  `/sign-in` and `/sign-up`.

---

## Notes & gotchas

- **IPv6 binding — the two runtimes differ, do not "fix" the backend to `::`.** `*.railway.internal` is
  dual-stack (A **and** AAAA records) on environments created after Oct 2025. Node/libuv leaves dual-stack
  on, so `next start -H ::` serves both families — that's why the frontend binds `::`. Python does the
  opposite: `asyncio.create_server` explicitly sets `IPV6_V6ONLY` ("Disable IPv4/IPv6 dual stack support",
  `base_events.py`), so `uvicorn --host ::` is IPv6-**only** — Railway's healthcheck and public edge come
  in over IPv4 and the deploy dies with `1/1 replicas never became healthy`. So the backend binds
  `0.0.0.0`, and the frontend pins `NODE_OPTIONS=--dns-result-order=ipv4first` so a server-side fetch
  never picks the AAAA record and hangs for undici's 10s `UND_ERR_CONNECT_TIMEOUT`. Symptom of getting
  this wrong: SSR pages fail *intermittently* (per-connection coin flip) while the client-side proxy
  routes look fine. The ClickHouse/MinIO templates already bind both.
- **BUILD_SHA comes from the build, not a variable.** Every audit run records the commit its backend
  image was built from. `Dockerfile.backend` declares `ARG RAILWAY_GIT_COMMIT_SHA`, which is how a
  Railway-provided variable reaches a Docker build, and bakes it into the image as `BUILD_SHA`.
  Railway sets it only for deploys triggered from GitHub; a `railway up` from a laptop records a
  blank (unknown) commit. `backend.json` and `worker.json` need nothing for it, and do not set
  `BUILD_SHA` as a service variable: it would replace the image's value.
- **PORT.** Railway injects `$PORT`; the start commands honor it. We pin `PORT=8000` on backend so the
  frontend can reach it privately at a known port (`TRACELY_API=http://${{backend.RAILWAY_PRIVATE_DOMAIN}}:${{backend.PORT}}`).
- **Private vs public.** Service-to-service uses `http://<svc>.railway.internal` (already encrypted —
  no TLS, no egress cost). Only `backend` (SDK/CI ingest) and `frontend` (UI) need public domains; the
  browser never calls the backend directly (the Next server proxies everything).
- **`NEXT_PUBLIC_AUTH_MODE` is build-time-inlined.** Changing it requires a frontend rebuild (Railway
  rebuilds on each deploy, so a redeploy is enough).
- **Postgres driver URLs.** The app needs `postgresql+asyncpg://…` (runtime) and `postgresql+psycopg://…`
  (Alembic); we build both from the pgvector template's `PG*` parts since we can't re-prefix its
  `DATABASE_URL`.
- **Rotate the dev key.** Seeding creates the well-known `tracely_dev_key` for continuity. On a public
  deployment, mint a fresh ingest key and retire it (it's a project secret).
- **Scaling the worker.** The start command honors `CELERY_POOL` / `CELERY_CONCURRENCY` (defaults
  `solo` / `1`). First knob: set `CELERY_POOL=prefork CELERY_CONCURRENCY=4` on the worker service;
  beyond that, add `numReplicas` in the dashboard.

## The published template

The button at the top points at Tracely's published Railway template
(`railway.com/deploy/n5n_LE`) — the seven services above with their env wiring serialized.

**Re-publishing after a change to the topology** (a new service, a renamed variable): wire it in a
project, then **Project → Settings → Generate Template**. Railway mints a new template id, so
update the button URL in this file, the root [`README.md`](../../README.md) and the docs site's
[self-hosting page](../../docs/pages/self-hosting.mdx) together. Ordinary code changes need no
re-publish — template deploys track the repo.
