# `docs/` — Tracely documentation site

A [Nextra](https://nextra.site) (Next.js + MDX) site: how to send traces with the
**`tracely-ai`** SDK, evaluate and gate agents, use the app, and self-host.

## Run it

```bash
cd docs
pnpm install
pnpm dev            # http://localhost:3002  (live reload)
```

## Build / deploy

```bash
pnpm build          # production build
pnpm start          # serve the build on :3002
```

It's a standard Next.js app — deploy to Vercel/Netlify/any Node host (`next build` + `next start`),
or `make docs` from the repo root for local dev.

## Layout

| Path | What |
|---|---|
| `pages/*.mdx` | the content (one file per nav entry) |
| `pages/product/*.mdx` | the product guide — one page per app screen, with screenshots; the app's **Docs ↗** pills deep-link here (`/product/<page>#<section>`), so keep headings stable |
| `public/screenshots/` | app screenshots (1200 px wide @2×, dark theme, 256-colour PNG). Embed them as Markdown images, which adds click-to-zoom |
| `public/tour/` | the video walkthroughs; `full.mp4` is the narrated 19-minute tour |
| `components/Cards.jsx` | the link-card grid |
| `styles/globals.css` | design tokens for light and dark, and theme overrides |
| `pages/_meta.js`, `pages/product/_meta.js` | sidebar groups, order and labels |
| `pages/_app.jsx` | required Nextra app shell |
| `theme.config.jsx` | logo, links, footer, colors |
| `next.config.mjs` | the Nextra plugin wiring |

Keep it in sync with [`sdk/`](../sdk/README.md) — the API reference mirrors the SDK's public surface.
