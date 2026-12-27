import { useRouter } from "next/router";
import { useConfig } from "nextra-theme-docs";

const REPO = "https://github.com/Jwuthri/Tracely-ai";
const SITE = "https://tracely-ai.com";
const DOCS = "https://doc.tracely-ai.com";

// The app's sidebar mark (frontend/app/components/Sidebar.tsx), so docs and product share a face.
const Logo = () => (
  <span className="logo">
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M12 2 22 12 12 22 2 12Z" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
      <circle cx="12" cy="12" r="2.8" fill="currentColor" />
    </svg>
    <b>Tracely</b>
    <i>Docs</i>
  </span>
);

const config = {
  logo: <Logo />,
  logoLink: "/",
  project: { link: REPO },
  docsRepositoryBase: `${REPO}/tree/master/docs`,
  // The app's `signal` in each theme. Comma-separated: Nextra puts these inside rgb(…, alpha).
  color: { hue: { light: 191, dark: 187 }, saturation: { light: 96, dark: 85 }, lightness: { light: 27, dark: 53 } },
  backgroundColor: { light: "249,251,253", dark: "9,11,16" },
  darkMode: true,
  nextThemes: { defaultTheme: "dark" },
  navigation: { prev: true, next: true },
  // Docs sit on their own subdomain, so "back to the product" has to be a link — there is no
  // shared shell to climb out through. With the footer gone this is the only one, on every page.
  navbar: {
    extraContent: (
      <a href={SITE} className="site-link">
        tracely-ai.com ↗
      </a>
    ),
  },
  // No footer. `component: null` drops Nextra's whole footer slot, not just its content — a
  // `content`-only override would still leave the empty bordered bar behind.
  footer: { component: null },
  // Overriding `head` REPLACES Nextra's default, which is the only thing that emits <title> and
  // <meta description> — the previous static fragment silently shipped every docs page with no
  // title at all. Anything set here must therefore cover those too.
  head: function Head() {
    const { asPath } = useRouter();
    const { title: pageTitle, frontMatter } = useConfig();
    // Docs live on their own subdomain, so each page needs its own self-canonical — otherwise
    // /cli, /cli/ and /cli?x= all compete with each other as separate results.
    const url = `${DOCS}${asPath === "/" ? "" : asPath.split("?")[0].split("#")[0]}`;
    // The landing page gets a search-facing title of its own instead of the "… — Tracely docs" suffix.
    const title =
      asPath.split(/[?#]/)[0] === "/"
        ? "Tracely docs — tracing, evaluation and CI gates for AI agents"
        : `${pageTitle} — Tracely docs`;
    const description =
      frontMatter.description ||
      "Trace your AI agents, grade every run, and turn production failures into tests that gate a pull request.";
    return (
      <>
        <meta name="viewport" content="width=device-width, initial-scale=1.0" />
        <meta name="theme-color" content="#090b10" media="(prefers-color-scheme: dark)" />
        <meta name="theme-color" content="#f9fbfd" media="(prefers-color-scheme: light)" />
        <title>{title}</title>
        <meta name="description" content={description} />
        <link rel="canonical" href={url} />
        <meta property="og:url" content={url} />
        <meta property="og:site_name" content="Tracely" />
        <meta property="og:title" content={title} />
        <meta property="og:description" content={description} />
        <meta name="twitter:card" content="summary_large_image" />
      </>
    );
  },
  sidebar: { defaultMenuCollapseLevel: 1, toggleButton: true },
  toc: { backToTop: true, title: "On this page" },
  editLink: { content: "Edit this page on GitHub" },
  feedback: { content: "Question? Give us feedback", labels: "documentation" },
};

export default config;
