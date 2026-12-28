"use client";

import { DesktopCanvas } from "./DesktopCanvas";
import { blankDesktop } from "./desktopFrame";
import { useEffect, useRef, useState } from "react";

type Props = {
  session?: string;
  rollout?: string;
  onFallback: () => void;
  onReady?: (playing: boolean) => void;
};

// The sandbox encodes 1280x800 High Profile level 3.2 plus AAC-LC.
const mime = 'video/mp4; codecs="avc1.640020, mp4a.40.2"';

function decode(data: string) {
  return Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
}

export function LiveStream({ session, rollout, onFallback, onReady }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const [muted, setMuted] = useState(true);
  const [blank, setBlank] = useState(false);
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    const player = video.current!;
    if (!window.MediaSource?.isTypeSupported?.(mime)) {
      onFallback();
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    let url: string | undefined;
    let buffer: SourceBuffer | undefined;
    let generation: string | undefined;
    let after = -1;
    let lastMedia = Date.now();
    let failures = 0;

    function wait(target: EventTarget, event: string, work: () => void) {
      return new Promise<void>((resolve, reject) => {
        const done = () => {
          target.removeEventListener("error", failed);
          resolve();
        };
        const failed = () => reject(new Error("Media unavailable"));
        target.addEventListener(event, done, { once: true, signal });
        target.addEventListener("error", failed, { once: true, signal });
        work();
      });
    }

    async function next() {
      if (signal.aborted) return;
      if (document.hidden) {
        player.pause();
        after = -1;
        lastMedia = Date.now();
        timer = setTimeout(next, 500);
        return;
      }
      let delay = 250;
      try {
        const response = await fetch("/api/desktop", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ op: "stream", session, rollout, generation, after }),
          signal,
        });
        const chunk = await response.json();
        if (signal.aborted) return;
        if (chunk.fallback || chunk.expired) return onFallback();
        if (!response.ok || chunk.error) throw new Error("Waiting for desktop");
        failures = 0;
        if (chunk.segment) {
          if (!buffer || generation !== chunk.generation || chunk.sequence !== after + 1) {
            if (url) URL.revokeObjectURL(url);
            const source = new MediaSource();
            url = URL.createObjectURL(source);
            await wait(source, "sourceopen", () => {
              player.src = url!;
            });
            if (signal.aborted) return;
            buffer = source.addSourceBuffer(mime);
            await wait(buffer, "updateend", () => buffer!.appendBuffer(decode(chunk.init)));
            generation = chunk.generation;
          }
          if (signal.aborted) return;
          await wait(buffer, "updateend", () => buffer!.appendBuffer(decode(chunk.segment)));
          if (signal.aborted) return;
          after = chunk.sequence;
          lastMedia = Date.now();
          const ranges = buffer.buffered;
          if (ranges.length) {
            const start = ranges.start(ranges.length - 1);
            const end = ranges.end(ranges.length - 1);
            if (player.currentTime < start || end - player.currentTime > 2.5) {
              player.currentTime = Math.max(start, end - 1);
            }
            if (player.paused && !document.hidden) void player.play().catch(() => setMuted(true));
            if (player.currentTime - ranges.start(0) > 16) {
              await wait(buffer, "updateend", () => buffer!.remove(0, player.currentTime - 10));
            }
            delay = end - player.currentTime < 1 ? 0 : 400;
          }
        }
      } catch {
        if (signal.aborted) return;
        if (++failures >= (rollout && !generation ? 60 : 6) || player.error) return onFallback();
        delay = 700;
      }
      if (signal.aborted) return;
      if (Date.now() - lastMedia > (rollout && !generation ? 45000 : 14000)) return onFallback();
      timer = setTimeout(next, delay);
    }
    void next();
    return () => {
      controller.abort();
      clearTimeout(timer);
      if (url) {
        player.removeAttribute("src");
        player.load();
        URL.revokeObjectURL(url);
      }
      onReady?.(false);
    };
  }, [session, rollout, onFallback, onReady]);

  return (
    <div className={session ? "absolute inset-0" : "relative h-full w-full"}>
      <video
        ref={video}
        aria-label="Live sandbox desktop"
        muted={muted}
        playsInline
        className={`h-full w-full rounded-lg bg-black ${session ? "object-fill" : "object-contain"}`}
        onTimeUpdate={(e) => {
          const player = e.currentTarget;
          setBlank(player.currentTime < 10 && blankDesktop(player));
        }}
        onError={onFallback}
        onPlaying={() => {
          setPlaying(true);
          onReady?.(true);
        }}
      />
      <DesktopCanvas video={video} fill={!!session} />
      {!playing && !session && (
        <span className="absolute inset-0 grid place-items-center text-sm text-white">
          Connecting to desktop…
        </span>
      )}
      {playing && blank && (
        <span
          role="status"
          className="pointer-events-none absolute inset-0 grid place-items-center text-sm text-white"
        >
          Desktop starting…
        </span>
      )}
      {playing && (
        <button
          type="button"
          className="absolute right-2 bottom-2 z-10 rounded-md bg-black/80 px-3 py-2 text-xs text-white hover:bg-black"
          onClick={() => {
            const player = video.current!;
            player.muted = !muted;
            setMuted(player.muted);
            void player.play().catch(() => setMuted(true));
          }}
        >
          {muted ? "Unmute" : "Mute"}
        </button>
      )}
    </div>
  );
}
