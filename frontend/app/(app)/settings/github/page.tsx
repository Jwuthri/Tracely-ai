import { DocLink } from "@/app/components/DocLink";
import { getJson } from "@/app/lib/api";
import { getAuthMode, getMe } from "@/app/lib/auth";
import { Repositories, type Connections } from "./Repositories";

export const metadata = { title: "GitHub" };

export default async function GitHubPage() {
  const [data, me] = await Promise.all([getJson<Connections>("/api/github-repositories"), getMe()]);
  return (
    <div className="space-y-7">
      <header className="reveal">
        <div className="flex items-center gap-3">
          <h1 className="font-display text-[24px] font-extrabold tracking-tight">GitHub</h1>
          <DocLink path="/product/fix-pull-requests" />
        </div>
        <p className="mt-1.5 text-[14px] text-fg-muted">
          Link an agent to its code, so an issue can propose a fix and open a draft pull request.
        </p>
      </header>
      <Repositories
        initial={data}
        canManage={getAuthMode() === "dev" || me?.role === "OWNER" || me?.role === "ADMIN"}
      />
    </div>
  );
}
