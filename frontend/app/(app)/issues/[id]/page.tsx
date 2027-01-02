import { redirect } from "next/navigation";
import { ApiError, getJson } from "@/app/lib/api";
import { SuggestedEvaluatorCard } from "@/app/components/SuggestedEvaluatorCard";
import LegacyDetail from "../../clusters/[clusterId]/page";
import { DetailView } from "./DetailView";
import type { Detail, Fix } from "../types";
import "../issues.css";

export default async function Issue({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ focus?: string; offset?: string }>;
}) {
  const { id } = await params;
  const { focus = "", offset = "0" } = await searchParams;
  const position = Math.max(0, Math.floor(Number(offset) || 0));
  const d = await getJson<Detail>(
    `/api/issues/${encodeURIComponent(id)}?focus=${encodeURIComponent(focus)}&offset=${position}`
  ).catch((e) => {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  });
  if (!d) return <LegacyDetail params={Promise.resolve({ clusterId: id })} />;
  if (d.redirect) redirect("/issues/" + encodeURIComponent(d.redirect));
  // Its own request: the diff is source code, which only a signed-in person may read.
  const fix = await getJson<Fix>(`/api/issues/${encodeURIComponent(d.id)}/fix`).catch(() => null);
  return (
    <div className="issues space-y-5">
      <a href="/issues" className="ilink">
        ← Issues
      </a>
      <DetailView key={d.id + position + JSON.stringify(d.triage)} issue={d} offset={position} fix={fix} />
      {d.suggested_evaluator && <SuggestedEvaluatorCard ev={d.suggested_evaluator} />}
    </div>
  );
}
