"use client";

import { usePathname } from "next/navigation";
import { useRef, useState } from "react";
import { DOCS_URL } from "@/app/lib/site";
import { clipFor } from "@/app/lib/watch";

/** "Watch me ▶" pill beside "Docs ↗": plays the short video about this page, or this tab of it.
 *  Give `clip` for a panel that is not a page, such as the assistant. */
export function WatchLink({ clip }: { clip?: string }) {
  const path = usePathname();
  const dialog = useRef<HTMLDialogElement>(null);
  const [playing, setPlaying] = useState("");
  const [failed, setFailed] = useState(false);
  if (!clip && !clipFor(path ?? "")) return null;

  return <>
    <button type="button" aria-haspopup="dialog" title="Play a short video about this page"
      className="inline-flex shrink-0 items-center gap-1 rounded py-1 text-xs font-medium text-fg-muted transition-colors hover:text-signal"
      onClick={() => {
        // The tab is read on click: a page can change its tab without a new pathname.
        setPlaying(clip ?? clipFor(path!, window.location.search)!);
        setFailed(false);
        dialog.current?.showModal();
      }}>
      Watch me <span aria-hidden className="text-[9px]">▶</span>
    </button>
    <dialog ref={dialog} aria-label="Video about this page" onClose={() => setPlaying("")}
      onKeyDown={e => e.stopPropagation()} // Escape closes the video, not the panel behind it
      onClick={e => { if (e.target === e.currentTarget) dialog.current?.close(); }}
      className="m-auto w-[min(94vw,1200px,150vh)] max-w-none overflow-hidden rounded-2xl border border-line-bright bg-ink-900 text-fg shadow-xl backdrop:bg-black/70">
      {playing && (failed
        ? <p role="alert" className="p-8 text-sm text-warn">This video could not be loaded.</p>
        // Captions are drawn into the picture.
        : <video key={playing} src={`/watch/${playing}.mp4`} controls autoPlay playsInline
            onError={() => setFailed(true)} className="block aspect-video w-full bg-black" />)}
      <div className="flex items-center justify-between gap-4 px-4 py-3 text-xs">
        <a href={`${DOCS_URL}/tour/index.html`} target="_blank" rel="noreferrer" className="text-fg-muted hover:text-signal">
          Watch the full walkthrough ↗
        </a>
        <button type="button" className="btn-ghost" onClick={() => dialog.current?.close()}>Close</button>
      </div>
    </dialog>
  </>;
}
