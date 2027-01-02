# `frontend/` — the Tracely web app

Next.js (App Router) UI for the whole product spine — **Observe → Triage → Test → Ship → Insights**. TypeScript, Tailwind CSS, and a deliberately tiny dependency set (only `clsx` on top of `next`/`react`).

- **Next.js 15** (App Router, RSC) · **React 19** · **Tailwind CSS 3.4** (config in [`tailwind.config.ts`](tailwind.config.ts)) · **clsx**.
- No component library, no data-fetching library, no chart library — charts are hand-rolled SVG, tables are real `<table>`s, state is plain React hooks. This keeps the bundle small and the rendering legible.

```bash
# needs the backend running (see ../README.md). Then:
pnpm install        # or npm install
pnpm dev            # http://localhost:3001   (in Docker it's :3001 too)
```
Two env vars (server-side only): `TRACELY_API` (default `http://localhost:8000`) and `TRACELY_KEY` (default `tracely_dev_key`).

---

## How data flows (the one pattern to know)

There are **two** ways the UI talks to the backend, and which one you use depends on whether the component is a Server or Client Component:

- **Server Components (pages)** call [`app/lib/api.ts`](app/lib/api.ts) **directly** — these run on the server, attach `Authorization: Bearer ${TRACELY_KEY}`, and fetch the backend with `cache: "no-store"`. The key never reaches the browser.
- **Client Components** (the interactive table, the ⌘K palette, action buttons) fetch **Next route handlers under [`app/api/`](app/api/)** instead. Each handler is a thin proxy that re-issues the request to `TRACELY_API` with the Bearer key + `no-store`. This keeps the key + API base server-side and gives the browser clean typed JSON.

> Rule of thumb: a page renders with `lib/api.ts`; anything that fetches *after* a click (lazy expand, search, promote, run gate, SSE eval stream) goes through an `app/api/*` proxy.

---

## App shell

| File | Role |
|---|---|
| `app/layout.tsx` | Root layout: `_providers` (auth context) + `Sidebar` + content (`Topbar` + `<main>`) + `CommandPalette`. Loads display/sans/mono fonts. `<main>` is capped at `max-w-[1240px]` (the trace table can break out of this — see Enlarge). |
| `components/Sidebar.tsx` | Left nav (244px), from `workspaceNavigation.ts`. The core loop is always visible (Trends, Traces, Issues, Regression cases, CI gates, Evaluators); **Production**, **Testing**, **Red team** and **Settings** are collapsible groups that open on the current page. Footer shows the project + `prod` env. |
| `components/DocLink.tsx` | The **Docs ↗** pill next to every page/panel title — deep-links into the docs site's product guide (`DOCS_URL` from `lib/site.ts` + a path such as `/product/trends#cross-metric-analysis`). Add one whenever a new screen or non-obvious panel ships, and a matching section under `docs/pages/product/`. |
| `components/WatchLink.tsx` | The **Watch me ▶** pill beside it — plays `public/watch/<name>.mp4`, the short video about this page or this tab. `lib/watch.ts` maps a URL to its video, and `lib/watch.test.ts` fails when a new page has none. |
| `components/Topbar.tsx` | Breadcrumbs + the ⌘K trigger + links to the product tour and Setup + the theme picker. |
| `components/TourBar.tsx` | The guided product tour, docked under the screen it explains. Its chapters and stops are data in `lib/tour.ts`, `/tour` lists them all, and progress is per person in `localStorage` (restartable from `/tour`). A new sidebar destination or `docs/pages/product/` guide needs a stop: `lib/tour.test.tsx` fails without one. |
| `components/CommandPalette.tsx` | ⌘K/Ctrl-K global search → `/api/search`; result types trace / issue / case / gate with keyboard nav. |
| `components/AccountMenu.tsx` | User avatar menu (top-right) — profile, sign out, links to settings. Renders only in `local`/`clerk` auth modes. |
| `components/ClerkOrgSwitcher.tsx` | Clerk mode only (dynamic import): Clerk's `OrganizationSwitcher`. The backend opens a Clerk org's workspaces only to a token naming that org, so changing org goes through Clerk; a change reloads the page so every fetch carries the new token. |
| `lib/auth/scope.ts` | Which saved workspace `authHeaders()` forwards as `X-Tracely-Project`. In Clerk mode only while the token names the org it was picked under (`tracely_project_org` cookie); otherwise the backend picks the token's own workspace instead of 403ing every request. |
| `app/_providers/` | Auth context provider + Clerk dynamic-import wrapper (auth mode is resolved server-side and passed down as a prop). |
| `app/globals.css` + `tailwind.config.ts` | Theme tokens — `ink` (surfaces), `line` (borders), `fg`/`fg-muted`/`fg-faint` (text), `signal` (cyan accent), `ok/fail/warn/info`, `hilite` (the white-on-dark / ink-on-light tint), span-type colors `t_agent/t_llm/t_tool/…` and `syn-*` (JSON highlighting). Every one is a CSS variable, so the palette has **five themes** (see below). Utilities: `.card`, `.hairline`, `.reveal` (staggered fade-up), `.bg-grid`. |

## Route groups

```
app/
  (marketing)/      # public landing page at "/" — bare layout, no sidebar, no auth
  (auth)/           # sign-in, sign-up, register, login, accept-invite + layout
  (app)/            # authenticated app shell
    dashboard/      # the dashboard — "/" belongs to marketing now
    settings/
      api-keys/     # API key management
      alerts/       # workspace alerts: list, /new, /[monitorId] — the flow builder
      team/         # member list + InviteManager
      account/      # account settings + change password (local mode)
```

## Pages (`app/**/page.tsx`)

All are **Server Components** unless noted; each lists the `lib/api.ts` calls it makes.

| Route | Fetches | Renders |
|---|---|---|
| `/` | — | **Public marketing landing page** (`(marketing)/`) — no auth, no app shell. Client component animated with GSAP; all motion behind `gsap.matchMedia("(prefers-reduced-motion: no-preference)")`. |
| `/dashboard` | — | **Not a page** — `next.config.mjs` 307s it to `/trends` (the landing page), so login, register, invites and the marketing CTAs keep a stable front door. |
| `/traces` | `getSessions` | `TracesExplorer` (filter + search + date range) wrapping the hierarchical **TraceTable** in list mode. |
| `/traces/[traceId]` | `getTrace` | Single trace header (spans/latency/**usage totals**, `PromoteButton` if failing) + `SingleTraceView`: the Conversation \| Detailed switch with a Timeline tab beside it, + an Agents drawer. `?view=` picks the view (see [Conversation view](#conversation-view)). |
| `/sessions/[threadId]` | `loadConversation` (`lib/conversation.ts`) | A conversation: builds a `ConvNode` with all turns + spans and renders it as a chat (Conversation) or as the pre-expanded **TraceTable** in detail mode (Detailed). `?view=conversation \| detailed \| timeline` picks the view. |
| `/sessions/[threadId]/replay` | `loadConversation` + client → `/api/session-replay` | Conversation replay — the thread acted out on one scrubable clock: a lane per agent (sub-agents nested), step log following the playhead, containers drawn as hollow envelopes. |
| `/sessions/[threadId]/fleet` | `loadConversation` + client → `/api/session-replay` | Conv fleet — the same script as a pixel office: a desk per agent, skills at the library, tools at the wall, delegations walking over with speech bubbles, thought clouds while thinking; click a character for its personnel file (declared agent-definition + observed models/tools), or a book on the library / a tool on the wall for its card (declared description, who used it, last result). |

**Conversation chrome.** Conversation, Detailed, Timeline, Replay and Fleet are lenses on one thread, so all three pages call `loadConversation` and render the same `ConversationHeader` + `ConversationTabs` (`components/ConversationChrome.tsx`): identical header, identical tab strip, only the body changes. The first three are client state on `/sessions/[threadId]` (links from Replay/Fleet); Replay/Fleet are routes, linked from the same strip. The share page and eval recordings show only Table / Timeline. The evals verdict pill in that strip is the link to `/evals`.
| `/sessions/[threadId]/evals` | `getChainProgress` + `getSession`/`getTrace` per eval level | How Tracely graded this conversation: the sequential-chain status card (per column: turns chained, up-to-date/behind, last payload) above one tab per eval level (`eval:<thread>:step\|msg\|conv` recordings). |
| `/clusters` | `getClusters` | Failure-cluster table + `RebuildButton` ("Analyze failures"). |
| `/clusters/[clusterId]` | `getCluster` | Issue detail — histogram, description, proposed fix, suggested evaluator (`CodeBlock`), member traces, `ClusterActions`. |
| `/cases` | `getCases` | Regression cases — title, status, fail→pass contract, last verdict, source trace. |
| `/traces` | `getSessions` | Conversation list. `TracesExplorer`'s **Evals** filter chip re-queries with `evals=1` and shows ONLY Tracely's own runs (the judge's prompt and reply, the attacker's move, the POST to your endpoint), tagged `EVAL`/`SIM`; they open like any trace. It is the one filter that hits the server — the rest refine the loaded rows. |
| `/scenarios` | `getAgents`, `getScenarios` | Multi-turn conversations driven against the agent's HTTP endpoint — `ScenariosManager` (agent picker ranked by scenario count, `EndpointPanel`, list, inline create/edit via `ScenarioForm` + `TurnEditor`). |
| `/prompts` | `/api/prompts`, `…/{name}`, `…/versions`, `…/diff` | Saved prompts: content, versions, labels and the changes between two versions. |
| `/prompts/playground` | `/api/prompts`, `/api/datasets`, `/api/evaluators/models` | `PromptPlayground`: columns run side by side. Filled from `?name=&version=` (repeatable), `?trace=&span=` (`fromSpan` in `lib/prompts.ts`) or `?run=`. |
| `/audits` | `getAudits`, `getAuditCatalog`, `getAgents` | Behavioural audits — `AuditsManager` (list with each audit's last elicitation rate, and the create form: preset, behaviour, target mode with import-from-agent, judge panel, dimensions, budget). |
| `/audits/[auditId]` | `getAudit` | One audit — `AuditDetail`: run button, seeds (add / enable / delete), past runs, and the dimensions a run judges. |
| `/audits/[auditId]/runs/[runId]` | `getAuditRun` | One run: the elicitation rate and verdict counts (server-rendered, polled by `GateAutoRefresh` while running) and `AuditRunView` — a rollout × dimension table; opening a row fetches that rollout's transcript through `/api/audit-rollouts/[id]`. |
| `/cases/[caseId]` | `getCase` | Case detail — assertions, reference trajectory, `CandidatePicker` + replay history. |
| `/gates` | `getGates`, `getAgents`, `getCases` | Gate runs — result, agent/env/ref, passed/failed/skipped, plus `RunGateButton` (agent picker, ranked by promoted-case count — no hardcoded slug). |
| `/gates/[gateId]` | `getGate` | Gate detail — status banner, soft warnings, per-case verdicts. |
| `/trends` | `getTrends` | Insights — daily traces/failures and gate pass/fail charts + `EvalCostPanel` + `MetaAnalysisPanel` (per-agent cross-metric analysis). |
| `/trends?view=dashboards` | `getDashboards` | Custom dashboards. Each `MetricChart` posts its own query to `/api/metrics/query`; `lib/metrics.ts` holds the choices the editor offers. Series colours are the `--c-s1…8` tokens, in a fixed colour-blind-safe order. |
| `/settings/api-keys` | — | API key management (create/revoke ingest keys; a value is shown once). |
| `/settings/alerts` | `getMonitors` | Alert rules — a use-case gallery that opens a pre-drawn flow, plus each rule's trigger, its flow as a strip, arm toggle and last-fired line (`AlertsList`). |
| `/settings/alerts/new` | `getAgents`, `getEvaluators` | A new rule, optionally seeded from `?recipe=<i>` (ids are minted here, so a recipe is data, not a half-saved rule). |
| `/settings/alerts/[monitorId]` | `getMonitor`, `getAgents`, `getEvaluators` | The flow builder: React Flow canvas + docked inspector, the assistant panel, a real test run and the last ten runs (`RuleEditor`). |
| `/settings/github` | `/api/github-repositories` | Which repository holds each agent's code (`Repositories`): connect, replace, disconnect. The token is write-only. |
| `/settings/team` | — | Team members list + `InviteManager` (send/revoke invitations). |
| `/settings/data` | `getStats` | What the project holds (traces/spans/agents/cases) + the `WipeDataPanel` danger zone (delete all project data, typed confirmation). |
| `/settings/account` | — | Account settings + `ChangePasswordForm` (local auth mode). |

## Data layer

- **`app/lib/api.ts`** — server-side fetchers + all shared types. One function per backend endpoint (`getSessions`, `getSession`, `getTrace`, `getClusters`, `getCases`, `getGates`, `getTrends`, `getStats`, …) plus the type model the whole UI shares: `SpanOut`, `EvalScore`, `Thread`/`ThreadTurn`/`FullTurn`/`ConvNode` (the conversation→turn→span tree), `EvalCase`, `FailureCluster`, `GateRun`, `Stats`, `Trends`.
- **`app/lib/alerts.ts`** — the trigger half: `TRIGGERS` (the six condition types, their family and which fields each shows), `RECIPES` (the gallery, each with a starter flow), `triggerSummary`, and `toBody`/`fromMonitor`/`draftProblem`. `toBody` sends only the fields the chosen trigger uses — a leftover `threshold` on an event condition would read as a filter nobody set. Unit-tested in `alerts.test.ts`.
- **`app/lib/ruleFlow.ts`** — the flow half, and **the file that has to match the backend exactly**: dedupe edges → BFS reachability from `__rule_trigger__` → Kahn with sorted-id tie-breaks, plus ancestors (positional `steps[i]`), `flowToStepDrafts`, `buildFlowFromRule`, the step palette and the `{{ token }}` splitter. `domain/alerting/flow.py` implements the same three stages; if they drift, a rule runs differently than it looked on screen. Tested in `ruleFlow.test.ts` against the same cases as `backend/tests/test_alert_flow.py`.
- **`app/lib/evaluators.ts`** — evaluator CRUD helpers + types (`EvaluatorRow`, `EvaluatorTemplate`, `EvaluatorLevel`), the models/cost lookups, and `resolvePromptPreview`. Wraps the `/api/evaluators/*` proxies for client-side fetches.
- **`app/lib/apiError.ts`** — `errorDetail(body, fallback)`: a failed proxy call's `detail` as text, whether a router's sentence or FastAPI's 422 list (rendered raw, that list crashed the page). Tested in `apiError.test.ts`.
- **`app/lib/sessionPath.ts`** — the backend path of one conversation for the `app/api/sessions/[id]/*` proxies. Next decodes a route handler's params, so the thread id is encoded again (an id like `order#123` otherwise loses everything after `#`). Tested in `sessionPath.test.ts`.
- **`app/lib/templateVariables.ts`** — the client mirror of the backend `@VARIABLE` catalog (names, descriptions, applicable levels, nested props) + the `@VARIABLE` regex; drives the advanced editor's highlighting + autocomplete.
- **`app/lib/usage.ts`** — pure token/cost derivation, shared by the table **and** the detail-page headers so they compute identically. `spanUsage`/`turnUsage`/`convUsage` aggregate input/output/thinking tokens; `rateFor` prices them from a per-model rate table; `usageSummary`/`fmtUsd` format. `total_tokens` = input + output (matches the backend total); thinking tokens are surfaced separately.
- **`app/api/*/route.ts`** — the client→backend proxies: `session` (lazy-load a conversation's turns), `trace` (lazy-load a turn's spans), `search` (⌘K), `evaluators/` (CRUD + generate + models/cost + `resolve` preview), `evaluations/run` (SSE run stream), `meta-analyses/` (agents/run/latest), `sessions/[id]/` (rolling-summary + agents), `assistant` + `assistant/chats/` + `assistant/upload` + `assistant/files/` (the chat widget: one turn as a piped SSE stream, its history, and attachments in and out), `onboarding` (quest counts), `auth/` (me/login/register/logout/change-password/invite/accept-invite/projects/switch), plus action proxies (`promote`, `cluster`/`cluster-rebuild`, `gate`, `replay`). Each forwards to `TRACELY_API` with the Bearer key + `no-store`.

## Components

**`TraceTable.tsx`** is the centerpiece — a real `<table>` rendering the **Conversation → Message → Step** tree (modeled on a TurnWise-style spreadsheet):
- **Column groups** with level badges and subtle group dividers: **C** (conversation: title, time, duration, summary, **metadata**, usage), **M** (message/turn: role, #, time, duration, content, usage), **S** (step/span: #, type, time, duration, agent, model, name, input, output, usage). Depth-coloured left borders (C=blue, M=green, S=purple).
- **Evaluator columns** — each enabled evaluator appears as a dynamically-loaded column. The header is a button that opens `AddColumnModal`; cells render a score pill (value + verdict badge) that opens a floating `FloatingPanel` (via `JsonView.tsx` Pill/FloatingPanel) with the full score detail. PASS/FAIL/numeric/boolean/text/JSON outputs each render appropriately. Clicking the pill does not propagate to row navigation (portal event isolation).
- **Rich cells:** any message object (`{role, content}`) — including assistant **completions** — renders as a compact role pill that opens a floating bubble panel; raw structured data with no `role` → a `{ }`/`[ ]` JSON pill with a syntax-highlighted panel; multimodal message content → text + clickable image/file chips; per-level **usage** → a Σ pill with a Tokens/Cost breakdown; `THINKING` is a first-class span type. Floating panels use `createPortal` to escape the table's overflow.
- **Two modes:** *list* (seeded with conversation summaries; turns + spans **lazy-load** on expand via the `/api/session` and `/api/trace` proxies) and *detail* (the whole tree pre-seeded, everything open).
- **Controls:** Expand/Collapse All (cascades to the step level), a Columns visibility menu, an Enlarge (full-width breakout) toggle, and the **+ Add Column** button to manage evaluator columns — all **persisted to `localStorage`**.
- **`trace-table/` holds the parts that aren't about tables:** `content.tsx` (how a payload becomes readable — chat transcripts, multimodal blocks, tool calls, state writes, and the badges that label them; it knows PROVIDER SHAPES, touches none of the table's state, and is tested against real wire payloads in `content.test.tsx`), `format.ts` (pure text/number helpers), `useConversationTree.ts` (what is open and what has been fetched — the lazy Conversation→Turn→Step tree; `undefined` = never asked, `"loading"` = in flight, `[]` = asked and failed, so a broken row settles instead of retrying forever), `columns.ts`, `icons.tsx`.

| Component | Role |
|---|---|
| `TracesExplorer.tsx` | `/traces` filter (All/Failing/Multi-turn) + search + `DateRangePicker`, wrapping `TraceTable` (list mode). |
| `SingleTraceView.tsx` | One trace, two ways: Conversation (`chat-view/ConversationView`) or Detailed (`TraceTable` detail), with Timeline (`Waterfall`) as a tab beside the switch, plus an Agents drawer button (evaluations are inline columns now — no Evaluations tab). |
| `SessionView.tsx` | Conversation-level view: the same switch, with Detailed wrapping `TraceTable` (detail mode) + the Agents drawer (`AgentsSidePanel`). The switch is offered only with `views` (the real conversation page); the share page and eval recordings stay detailed. |
| `chat-view/` | The Conversation view. `bubbles.ts` is the pure mapping (turn → user bubble, tool lines with their caller, assistant bubble with its model, the Steps waterfall, verdict in plain words; tested in `bubbles.test.ts`), `ConversationView.tsx` draws it, `ViewSwitch.tsx` is the segmented control. |
| `Waterfall.tsx` | Gantt-style span timeline (bars by type, depth-indented, I/O on expand). |
| `IO.tsx` | Smart input/output renderer (chat arrays → bubbles, objects → JSON, else text). |
| `JsonView.tsx` | Shared JSON rendering primitives: `HighlightedJson`, `prettyJson`, `Pill`, `FloatingPanel`, `IconBox`, `JsonPill`, `ExpandableText`, `Plain`. Used by the table, timeline, and attributes panel. |
| `AddColumnModal.tsx` | Multi-step modal for adding/editing evaluator columns: pick type (browse catalog / manual / AI-generate) → pick granularity level → configure (basic prompt **or** advanced `@VARIABLE` editor + live preview, output type, model, threshold, output schema, targeting/sampling/advisory). |
| `AdvancedPromptEditor.tsx` | The advanced judge prompt editor — a transparent `<textarea>` over a synced highlight overlay (so `@VARIABLE` tokens glow), with `@`/`.`-triggered autocomplete at the caret. |
| `VariableAutocomplete.tsx` | The presentational autocomplete dropdown for the advanced editor (editor owns the candidate list + insertion). |
| `PromptPreview.tsx` | Live preview — resolves the advanced prompt against a real conversation/turn/step (`/api/evaluators/resolve`) with used (green) / missing (amber) variable badges. |
| `OutputSchemaBuilder.tsx` | Drag-and-drop JSON schema builder for LLM-judge `json` output type — fields with names, types, descriptions, and enum constraints. |
| `SuggestedEvaluatorCard.tsx` | The cluster-detail "Suggested evaluator" panel — opens the backend's creatable draft prefilled in `AddColumnModal` to review/edit/save. |
| `MetaAnalysisPanel.tsx` | The Trends-page meta-analysis ("Analyze") — pick an agent, run, render patterns/correlations/outliers/recommendations, export as Markdown. |
| `AgentsSidePanel.tsx` | Right-side drawer (portal) listing a conversation's agents exactly as a judge reads `@AGENTS`: the SDK catalog merged with the tools the spans show offered/called, each tool marked by source (`agentsPanel.ts` holds the pure helpers). |
| `ModelProviders.tsx` | Settings → API keys → Model providers (connect a ChatGPT plan, check a local server), and the picker above the Assistant's message box. |
| `Assistant.tsx` | The in-app chat widget (bottom-right launcher → panel), mounted once in the `(app)` layout so it survives navigation and knows the current route. An **agent**: it reads this workspace's traces to answer and can create evaluators, scenarios and regression cases, so a turn takes tens of seconds and **streams** (`app/lib/assistant.ts` decodes the SSE) — the panel names the tool it is running, then types the answer out. Two views — the current conversation, and the history you can go back into — over `assistant_chats` in Postgres, so coming back tomorrow reopens where you left off (only *which* chat was last open is local). Attachments upload on pick, drop or paste: images render inline in the bubble, other files as download chips. Replies render through `Markdown.tsx`. The model runs on Tracely's own LLM key, not the workspace's, so it answers in a brand-new workspace too; its tools run as you. A turn can be **cancelled** (the send button becomes Stop, and closing the panel aborts too) — a tool loop left running costs real money nobody is reading. |
| `OnboardingQuest.tsx` | The gamified onboarding checklist — a progress-ring launcher in the `Topbar` opening a dropdown (panel portalled to `<body>`: the topbar is a `sticky z-20` stacking context). Steps derive from `/api/onboarding` counts + visited routes; daily challenges, score and streak live in `localStorage`. |
| `Markdown.tsx` | Minimal dependency-free Markdown renderer (used by previews + the meta-analysis panel). |
| `ChangePasswordForm.tsx` | Account-settings change-password form (local auth mode). |
| `alerts/AlertsList.tsx` | The `/settings/alerts` body: the use-case gallery (a click opens a pre-drawn flow) and the rule list — trigger, scope, the flow as a strip of step chips, arm toggle, last fired. |
| `alerts/RuleEditor.tsx` | The builder page body: name/description/arm, the canvas, the assistant panel, Save, a real test run and the run history. Owns the trigger draft; the canvas owns the graph and hands over a save payload on demand, so there is no second copy of the flow to drift. |
| `alerts/RuleFlowCanvas.tsx` · `useRuleFlow.ts` · `nodes.tsx` | The canvas: `ReactFlowProvider` + the pane, all state and handlers in the hook (the components are markup), and the two node types + the step picker. The trigger node is undeletable by filtering the *change*, nothing may connect INTO it, and clicking an edge blurs the inspector first so Backspace deletes the edge rather than a character. |
| `alerts/InspectorPanel.tsx` · `StepConfigForm.tsx` · `TriggerConfigForm.tsx` | The docked inspector: input chips │ config form │ declared outputs. Selecting the When node swaps the middle column for the trigger's own form, so configuring the trigger is the same gesture as configuring a step. |
| `alerts/VariableFields.tsx` | Template fields: a draggable variable chip, and the input/textarea that accept one. A native field with transparent text over an `aria-hidden` mirror that highlights `{{ tokens }}` — no editor library, and Backspace next to a token removes the whole token. |
| `alerts/AssistantPanel.tsx` | "Describe the alert you want" → a drafted flow pushed onto the live canvas via `replaceFlow`. It hands the page a draft and edits nothing itself. |
| `alerts/ExecutionCard.tsx` | One run, per step: what it **sent** (every field after templating) and what it **returned**. The rendered-config half is why a run explains itself without re-running. |
| `InviteManager.tsx` | Team invite flow (send invitation by email, list pending invitations, revoke). |
| `DateRangePicker.tsx` | Date range filter for the traces explorer. |
| `ui.tsx` | `Badge`, `verdictVariant`/`statusVariant`, `TypeChip` (span-type chip), and the shared form classes `FIELD` / `LABEL`. |
| `icons.tsx` | Inline stroke SVG icon set. |
| `CopyId.tsx` · `TimeAgo.tsx` · `CodeBlock.tsx` · `RowLink.tsx` | Copy-to-clipboard id chip · relative time (SSR-safe) · syntax-highlighted code w/ copy · clickable row wrapper. |
| `ScenariosManager.tsx` | The `/scenarios` page body: agent picker, endpoint panel, conversation list (row click opens the inline editor), and one `ScenarioForm` used for BOTH create and edit — a second form is how the two drift. |
| `LiveTarget.tsx` · `FrameworkCoverage.tsx` | What a person confirms before an audit messages a live agent, and the OWASP / NIST / MITRE coverage panel (per agent on Overview, per audit on its page). A tested category is never shown in green: tested is not safe. |
| `AuditsManager.tsx` · `AuditDetail.tsx` · `AuditRunView.tsx` | The three audit screens. `AuditRunView` renders a rollout from its checkpoint, not from spans: every branch the attacker rewound (dimmed), the attacker's own moves, and each judge's score with the messages it quoted. Pure rules (verdict tones, `formatRate` never showing nothing-graded as 0%) live in `lib/audits.ts`. |
| `TurnEditor.tsx` | Multi-turn conversation editor: one row per turn (a turn is a message, not a line), add/remove/reorder, plus each turn's optional `expect` + `tools` expectations behind a toggle. `idPrefix` namespaces field ids so a create form and an editor can be open at once. |
| `EndpointPanel.tsx` | Where Tracely calls the agent. The token is write-only — encrypted server-side, and the GET only reports `has_token`, so it is never rendered back into the browser. |
| `Toggle.tsx` | Themed on/off switch (`peer sr-only` + styled track, same idiom as `SelectBox`). Replaces `accent-signal` checkboxes, which render as the OS control and read as foreign. |
| `GateAutoRefresh.tsx` | Mounted only while a gate has no `finished_at`: re-fetches until the async simulated run settles. |
| `SaveAsScenarioButton.tsx` | On a session page — turns that production conversation into a scenario. |
| `DeleteCaseButton.tsx` | Delete one regression case from its detail page (`confirm()` → `DELETE /api/cases/{id}` → back to `/cases`). |
| `WipeDataPanel.tsx` | Settings → Data danger zone: type `DELETE` to arm, then `DELETE /api/project/data`; renders the per-table counts that came back. |
| `PromoteButton` · `RebuildButton` · `RunGateButton` · `CandidatePicker` · `ClusterActions` | The write actions (promote a trace, rebuild clusters, run a gate, replay a case, ignore/promote a cluster) — each POSTs an `app/api/*` proxy. |

## Conversation view

A trace or a conversation can be read two ways, picked with the **Conversation | Detailed** switch on `/traces/[traceId]` and `/sessions/[threadId]`:

- **Conversation** — a chat. User and assistant messages are bubbles in order; each tool call is one line (`gpt-4o called search_orders 250ms`) that opens to its arguments and result; the verdict sits on the turn it belongs to, in words ("Failed 1 of 3 checks", then each failed check and its reason). Shown without asking: the **model** that wrote each reply, the model that **called** each tool, and how **long** each model call and tool took — plus a per-turn **Steps** strip. Token counts, cost and span ids stay hidden until **Show details**, which also adds "Open this turn in the detailed view" — that switches view and scrolls to the turn's row (`data-turn` on the table's message rows).
- **Detailed** — the table. **Timeline** is a tab beside the switch, offered from both; while it shows, neither side of the switch is pressed.

How it is built:

- **No new fetch, no new endpoint.** The view renders from the `ConvNode` + `FullTurn[]` the detailed view already receives. `chat-view/bubbles.ts` maps them; provider shapes are still read by `trace-table/format.ts` (`classifyBlock` moved there so both views classify a content block the same way).
- **What a bubble is.** The user side is the LAST user message of the turn's input (an input is often the whole history); the reply is the last assistant message of its output. Tool lines come from `TOOL` spans, or — when a trace recorded none — from the model's `tool_calls` / `tool_use` blocks, paired with the `tool` messages sent back. Reasoning blocks are not shown. A reply that is a JSON document renders as data.
- **Who answered, who called, how long** — read from the spans, never guessed. The reply's model is the model of the call whose output IS the reply (a turn can end on another model's call: a guard, a sub-agent); when that call recorded no model, no model is named, even if another call of the turn recorded one. Only when no call's output is the reply (the run reshaped the text) does it fall back to the last model call, then to the turn's model — and only while the turn used one model; with several and no match, no model is named. A tool's caller is a model call whose output asks for that tool and that had ended when the tool started; a model call with no end time is never a caller this way. A TOOL span that carries a call id takes the request with that id, and so does every other TOOL span with the same id (a retry under that id, a tool recorded twice). The other runs, in start order, each take a request for their tool's name from the latest-starting such model call, and one request answers one run only, so a later re-run of the same tool by plain code is not credited to it, and a run without an id never takes a request that a run answers by id. A run that finds no request falls back to its parent when that is a model call. A model span wrapped in a model span (a trace instrumented twice) counts once, as the inner call. A tool that plain code ran, a model call that recorded no model, a call with no TOOL span (no duration), a span with no end time: each shows less, not a guess — `called search_orders`, no chip, no time. Tracely's own runs keep Input/Output and get the same model and duration; an audit's spans do not say which side (attacker or target) a model is, so no side is shown. Text a reader needs (a model, a duration) uses `fg-muted` or a type colour, not `fg-faint`, which is about 3.4:1 on the dark canvas.
- **The Steps strip** (`turnSteps`) is a small waterfall of a turn's model calls and tool runs: name, duration as text, and a bar placed where the step ran. Bars are placed, not stacked, so tools that ran in parallel overlap instead of adding up; time no step covers is the **other** row (drawn where the gaps are), and steps + other never exceed the turn. The slowest step says so in words, judged by the time a step spent itself less the steps inside it, through any spans in between (a tool that hands over to a sub-agent is not slow because the agent's model call is); child spans that are not steps (a retriever, an HTTP request) are the step's own work and count. A step is a button that scrolls to its tool line, to the reply it wrote, or to the first tool it asked for. More than six steps open as one summary line; a turn with fewer than two shows no strip. It is an `<ol>` with text durations; the bars are `aria-hidden`.
- **The verdict is the backend's.** `turn.verdict` already follows the one verdict policy; the view only words it. A `FAIL` score on a turn the policy did not fail is an advisory evaluator, shown apart as "flagged, without failing the turn" (the API does not mark a score as advisory, so on a turn that DID fail an advisory `FAIL` is listed with the others). A step that reported an error is shown beside the verdict, never as one: a turn can hit an error, recover and pass, and the page's verdict pill follows the checks. Conversation-level scores get one block at the end.
- **Odd turns say what they are** instead of rendering blank: only spans and no messages, tool calls and no reply, a message with no reply, one of Tracely's own runs (`tracely.internal.kind` — a banner, and Input/Output instead of User/Assistant). Long text and large JSON open collapsed; images draw inline; audio plays when the trace carries it (or an audit asset reference, through `/api/audit-assets`), and is named when it does not.
- **Which view opens** (`lib/traceViewMode.ts`, `lib/useTraceView.ts`): the URL's `?view=conversation | detailed | timeline`, then this browser's stored choice (`localStorage["tracely.traceView.mode"]`), then a default. The default is **Detailed for a browser that used Tracely before the switch existed** and **Conversation for a new one**. A click on the switch is remembered. A URL is not — opening a link must not change your own default — and neither is "Open this turn in the detailed view". The address bar always carries the view shown (`history.replaceState`), so a copied link opens the way its sender saw it.
- **The default is decided once, on the first page load**, by `PIN_DEFAULT_SCRIPT` in the root layout's inline script (next to the theme script, and for the same reason: before React runs). "Used before" means the browser already holds an item the app writes as it is used — the trace table's prefs, the Enlarge toggle, the onboarding quest. Deciding any later does not work: the trace list's table writes its prefs the moment it mounts, so by the time a trace page opens every browser looks like an old one.
- With no `?view=`, the choice is only known in the browser, so the body renders after mount (one frame) rather than server-rendering one view and swapping it.

## Key decisions (and why)

1. **Tiny dependency surface.** Only `clsx` beyond Next/React — no UI kit, table lib, or chart lib. The UI stays fast, legible, and fully in our control (the trace table needed bespoke rendering anyway).
2. **Server fetch for pages, proxy for clicks.** Pages fetch the backend directly (key stays server-side, no client waterfall); interactive fetches go through `app/api/*` so the key/API base are never in the browser and caching is forced off.
3. **Usage math lives in one pure module.** `lib/usage.ts` is shared by the client table and the server-rendered headers, so a step, a message, a conversation, and a page header always agree on tokens + derived cost.
4. **The trace table is a real `<table>`, lazy and rich.** Hierarchical conv→message→step with per-level columns and inline pills; list mode lazy-loads so `/traces` stays cheap, detail mode pre-seeds so a single conversation renders fully.
5. **Evaluators as dynamic columns.** Each enabled evaluator is a column in the same table — no separate Evaluations tab to navigate to. Adding a column is a guided modal flow; the column's scores stream in live via SSE.
6. **Portal event isolation for floating panels.** `FloatingPanel` renders into `document.body` via `createPortal`. The backdrop click calls `e.stopPropagation()` to break React's synthetic event bubbling and prevent row-navigation events from firing.
7. **Cost is derived in-app.** The backend doesn't trace cost, so price comes from a per-model rate table in `usage.ts`; one open question (see the PRD) is whether to compute `cost_details` at ingest instead so it's authoritative everywhere.
8. **Theme as tokens.** Semantic color tokens (`ink/line/fg/signal/ok/fail/...` + span-type colors) keep the UI consistent and make per-type/per-verdict styling declarative — and because every token is a CSS variable, one attribute repaints the whole app.

## Themes

`tailwind.config.ts` names no colour. Each one is `rgb(var(--c-x) / <alpha-value>)`, and every palette is one block in `app/globals.css`: `:root, [data-theme="dark"]` (the default) and one `[data-theme="<name>"]` per other theme. `app/lib/theme.ts` is the registry that names them.

| Theme | `data-theme` | What it is | Body text | Muted text | `ok` / `fail` / `warn` |
|---|---|---|---|---|---|
| Dark | `dark` | The default: near-black, cyan accent. | 16.5 | 7.8 | 10.2 / 7.3 / 11.8 |
| Light | `light` | Cool off-white canvas, white cards. | 16.5 | 5.9 | 5.1 / 5.1 / 5.3 |
| Midnight | `midnight` | Dim navy surfaces, softened accents, for long sessions. | 13.9 | 7.5 | 9.4 / 7.0 / 10.5 |
| Sepia | `sepia` | Warm light: cream canvas, paper cards, brown-black text. | 12.5 | 6.0 | 6.2 / 6.4 / 6.1 |
| High contrast | `contrast` | Black canvas, white text, borders bright enough to read as borders. | 21.0 | 14.4 | 14.3 / 9.2 / 14.5 |
| System | (none) | A choice, not a palette: resolves to Dark or Light from `prefers-color-scheme`. | | | |

The numbers are WCAG contrast ratios against the canvas (`ink`); on the card (`ink-800`) each is within 12% of it. `app/globals.theme.test.ts` computes them from the CSS and fails under 7:1 for body text or 4.5:1 (AA) for muted text and the verdict colours, on either surface.

Rules:

- **Never hardcode a colour in a component.** `bg-white/[0.04]` is a dark-theme assumption — use `bg-hilite/[0.04]`, which is white on a dark theme and ink on a light one. Raw Tailwind palette classes (`text-cyan-300`) are the same mistake; the JSON viewer uses `text-syn-str` and friends.
- **Every block or none.** A token missing from one theme silently inherits the dark value (white-on-white). `app/globals.theme.test.ts` fails the build for it, in every block.
- **The switch is `<html data-theme>`**, written before first paint by the inline script in `app/layout.tsx` and changed by the menu in `components/ThemePicker.tsx` (localStorage key `tracely-theme`, default dark). A React effect would flash. The script is `THEME_INIT_SCRIPT` from `lib/theme.ts`: it accepts every registered name, resolves `system`, falls back to dark on anything else, and re-applies when the OS scheme or another tab changes it.
- **`system` is stored, never painted.** localStorage holds `system`; `<html data-theme>` only ever holds a real palette name. So CSS has no `system` block and nothing duplicates the light tokens inside a media query.
- **A subtree can pin a theme** by setting `data-theme` on a wrapper — that is why the dark block is also keyed on `[data-theme="dark"]`. The marketing page (`app/(marketing)/layout.tsx`) and the Fleet office diorama do exactly that: they are art directed dark and stay dark whatever the app is set to. The picker's swatches use the same mechanism to show each theme's own colours without naming one.
- **Adding a theme** is three steps: a `[data-theme="<name>"]` block that defines every token and a `color-scheme`, an entry in `THEMES` (`lib/theme.ts`), and its row in the table above. The pre-paint script, the picker and the tests read the registry; a block with no entry, or an entry with no block, fails the test.
- Values are picked for **WCAG AA on their own surface** (body text ≥ 7:1, muted text and accents ≥ 4.5:1 on the canvas and the card) — keep that when adding one. Midnight, Sepia and High contrast also keep a verdict colour at 4.5:1 on its own 15% tint (`bg-fail/15`); High contrast holds 7:1 for every text step, faint included.
- `app/`, `middleware.ts` and `tailwind.config.ts` are the only paths volume-mounted into the Docker frontend, which is exactly what a palette change touches — edits show up on :3001 without a rebuild.
