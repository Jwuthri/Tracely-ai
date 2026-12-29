"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { stops } from "@/app/lib/tour";
import { DocLink } from "./DocLink";
import { IconX } from "./icons";

/** Reuse the tour's examples without changing the current page or tour position. */
export function PageHelp({docs}: {docs:string}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [demo,setDemo] = useState(false);
  const stop = stops.find(item => item.docs === docs);
  if (!stop) return <DocLink path={docs} />;
  return <>
    <button type="button" aria-haspopup="dialog" aria-label={"Help with " + stop.title}
      className="inline-flex min-h-9 items-center gap-1.5 rounded-md px-1.5 text-xs font-medium text-fg-muted transition-colors hover:bg-ink-700 hover:text-fg"
      onClick={()=>{setDemo(new URLSearchParams(location.search).get("demo")==="1");dialog.current?.showModal();}}>
      <span aria-hidden className="grid size-4 place-items-center rounded-full border border-current text-[11px]">?</span>
      Help
    </button>
    <dialog ref={dialog} aria-label={stop.title + " help"}
      className="fixed inset-y-0 left-auto right-0 m-0 h-dvh max-h-none w-full max-w-sm overflow-y-auto border-l border-line bg-ink-900 p-6 text-fg shadow-2xl backdrop:bg-black/40"
      onClick={e=>{if(e.target===e.currentTarget && e.clientX<e.currentTarget.getBoundingClientRect().left) dialog.current?.close();}}>
      <div className="flex items-center justify-between gap-3">
        <h2 className="font-display text-lg font-semibold">{stop.title}</h2>
        <button type="button" aria-label="Close help" className="btn-ghost min-h-10" onClick={()=>dialog.current?.close()}>
          <IconX aria-hidden className="size-4"/>
        </button>
      </div>
      <p className="mt-5 text-sm leading-relaxed">{stop.what}</p>
      <div className="my-6 border-l-2 border-signal pl-4">
        <h3 className="text-sm font-semibold">Try this</h3>
        <p className="mt-1 text-sm leading-relaxed text-fg-muted">{stop.tryIt}</p>
      </div>
      <div className="flex flex-wrap items-center gap-4 border-t border-line pt-4 text-sm">
        <DocLink path={docs}/>
        {docs!=="/product/guide" && <Link href={demo ? "/guide?demo=1" : "/guide"} className="text-signal hover:underline"
          onClick={()=>dialog.current?.close()}>Guided workflows →</Link>}
      </div>
    </dialog>
  </>;
}
