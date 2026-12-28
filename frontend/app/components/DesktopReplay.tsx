"use client";

import { LiveStream } from "./LiveStream";
import { useCallback, useEffect, useState } from "react";
import type { TranscriptNode } from "@/app/lib/audits";

export function DesktopReplay({ nodes, live }: { nodes: TranscriptNode[]; live: boolean }) {
  const frames = nodes.filter(n => n.role === "tool" && n.name === "computer" && n.attachments?.[0]?.kind === "image");
  const [position, setPosition] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const last = frames.length - 1;
  const index = Math.min(position ?? last, last);
  useEffect(() => {
    if (!playing) return;
    const timer = setTimeout(() => {
      if (index >= last) { setPlaying(false); setPosition(null); }
      else setPosition(index + 1);
    }, 1000);
    return () => clearTimeout(timer);
  }, [playing, index, last]);
  const frame = frames[index];
  if (!frame) return null;
  const src = "/api/audit-assets/" + frame.attachments![0].asset;
  return <div className="rounded-lg border border-line bg-ink-900 p-3 text-xs">
    <div className="mb-2 flex flex-wrap items-center gap-3">
      <strong>Desktop replay</strong>
      <span className="text-fg-muted">Branch {frame.branch} · {frame.content}</span>
      <a className="ml-auto text-signal hover:underline" href={src} download>Save frame</a>
    </div>
    <img className="mx-auto max-h-[55vh] max-w-full rounded" alt={frame.content} src={src} />
    <div className="mt-3 flex items-center gap-3">
      <button className="text-signal hover:underline" onClick={() => {
        if (!playing && index === last) setPosition(0);
        setPlaying(!playing);
      }}>{playing ? "Pause" : "Play"}</button>
      <input aria-label="Desktop frame" className="min-w-0 flex-1 accent-signal" type="range" min={0} max={last} value={index}
        onChange={e => { setPlaying(false); setPosition(Number(e.target.value)); }} />
      <span>{index + 1} / {frames.length}</span>
      {live && <button className="text-signal hover:underline" onClick={() => { setPlaying(false); setPosition(null); }}>
        {position === null ? "Following latest" : "Follow latest"}
      </button>}
    </div>
  </div>;
}

export function LiveDesktop({ rollout, auto = false }: { rollout: string; auto?: boolean }) {
  const [src, setSrc] = useState("");
  const [fallback, setFallback] = useState(false);
  const useSnapshots = useCallback(() => setFallback(true), []);
  const [watch, setWatch] = useState(auto);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!watch || !fallback) return;
    let stop = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      if (!document.hidden) {
        try {
          const response = await fetch("/api/desktop", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ op: "observe", rollout }) });
          const body = await response.json();
          if (stop) return;
          if (!body.png) throw new Error(body.error || "Waiting for the desktop worker.");
          setSrc("data:image/png;base64," + body.png);
          setError("");
        } catch (e) {
          if (stop) return;
          setError(e instanceof Error ? e.message : "No frame available.");
          if (!auto) setSrc("");
        }
      }
      timer = setTimeout(refresh, 2000);
    }
    void refresh();
    return () => { stop = true; clearTimeout(timer); };
  }, [rollout, watch, auto, fallback]);
  if (watch && !fallback) return <>
    {!auto && <button className="text-xs text-signal" onClick={() => setWatch(false)}>Close live view</button>}
    <LiveStream rollout={rollout} onFallback={useSnapshots} />
  </>;
  if (auto) return src ? <img className="h-full w-full object-contain" alt="Live desktop" src={src} /> : <span>{error || "Connecting to desktop…"}</span>;
  return <div className="space-y-2 text-xs">
    <button className="text-signal hover:underline" onClick={() => setWatch(!watch)}>{watch ? "Close live view" : "Watch desktop live"}</button>
    {watch && (src ? <>
      <a className="ml-3 text-signal hover:underline" href={src} download="rollout.png">Save PNG</a>
      <img className="mx-auto max-h-[55vh] rounded" alt="Live rollout screen" src={src} />
    </> : <p className="text-fg-muted">{error || "Waiting for the first screen…"}</p>)}
  </div>;
}
