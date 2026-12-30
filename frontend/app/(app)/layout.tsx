import { FocusAgentProvider } from "@/app/lib/focusAgent";
import { GuideSession } from "@/app/components/GuideSession";
import { Assistant } from "@/app/components/Assistant";
import { CommandPalette } from "@/app/components/CommandPalette";
import { MissingLlmKeyBanner } from "@/app/components/MissingLlmKeyBanner";
import { QuotaBanner } from "@/app/components/QuotaBanner";
import { Sidebar } from "@/app/components/Sidebar";
import { TestTabs } from "@/app/components/TestTabs";
import { Topbar } from "@/app/components/Topbar";
import { TourBar } from "@/app/components/TourBar";
import { getBillingUsage, getLlmKeyConfigured } from "@/app/lib/api";
import { getMe, requireSession } from "@/app/lib/auth";

// The dashboard is session-gated, so a crawler only ever sees a redirect — but say it explicitly:
// noindex is what stops a stray public deployment or a leaked link from being indexed.
export const metadata = { title: "Dashboard", robots: { index: false, follow: false } };

// Authed dashboard shell. requireSession() is defense-in-depth behind middleware; in dev mode it
// always resolves (synthetic ingest session) so the app stays open with no login wall.
export default async function AppLayout({ children }: { children: React.ReactNode }) {
  await requireSession();
  // One parallel round: identity + the two shell banners' probes (LLM key, quota). Serial awaits
  // here would add a per-navigation round trip for every banner.
  const [me, llmConfigured, usage] = await Promise.all([
    getMe(),
    getLlmKeyConfigured(),
    getBillingUsage(),
  ]);
  return (
    <FocusAgentProvider scope={me ? JSON.stringify([me.project_id, me.user_id]) : undefined}>
    <div className="workspace-shell flex min-h-screen bg-ink">
      <a href="#workspace-content" className="sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:not-sr-only focus:rounded-lg focus:bg-ink-700 focus:px-4 focus:py-2">
        Skip to content
      </a>
      <Sidebar me={me} />
      <div className="relative flex min-h-screen min-w-0 flex-1 flex-col">
        <Topbar me={me} />
        <MissingLlmKeyBanner configured={llmConfigured} />
        <QuotaBanner usage={usage} />
        {/* Reset project-specific client state (including live checks) on workspace changes. */}
        <main key={me?.project_id} id="workspace-content" tabIndex={-1} className="mx-auto scroll-mt-14 w-full max-w-[1240px] min-w-0 flex-1 px-4 pb-24 pt-5 sm:px-6 sm:pt-7 lg:px-8">
          <Assistant />
          <TestTabs />
          <GuideSession user={me?.user_id} project={me?.project_id}>{children}</GuideSession>
        </main>
        <TourBar user={me?.user_id} />
      </div>
      <CommandPalette />
    </div>
    </FocusAgentProvider>
  );
}
