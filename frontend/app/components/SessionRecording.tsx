"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { SpanOut } from "../lib/api";
import type { RolloutDetail, TranscriptNode } from "../lib/audits";
import { DesktopCanvas } from "./DesktopCanvas";
import { blankDesktop } from "./desktopFrame";
import { DesktopReplay } from "./DesktopReplay";

type Clip = { asset: string; start_ms: number };
type Event = { id: string; at: number; title: string; text: string; audio?: string; frame?: string };
const hash = /^[a-f0-9]{64}$/;
// Tool names a desktop agent calls: our Computer pack and Anthropic ("computer"), OpenAI ("computer_call", "computer_use_preview").
const desktopTool = /^(execute_tool )?computer(_call|_use\w*)?$/i;
const media = (id: string) => "/api/replay-media/" + id;
const clock = (seconds: number) => {
  const s = Math.max(0, Math.floor(seconds));
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
};

export function auditEvents(nodes: TranscriptNode[]): Event[] {
  const calls = new Map<string, number>();
  return nodes
    .flatMap((n) => {
      const at = Number(n.ts_ns) / 1e6;
      if (!Number.isFinite(at)) return [];
      for (const call of n.tool_calls ?? []) calls.set(call.id, Number(n.end_ns || n.ts_ns) / 1e6);
      const args = n.args ?? {};
      const action = String(args.action ?? n.name ?? n.role);
      const point =
        typeof args.x === "number" && typeof args.y === "number" ? " · " + args.x + ", " + args.y : "";
      const audio = n.attachments?.find((a) => a.kind === "audio");
      const frame = n.attachments?.find((a) => a.kind === "image");
      return [
        {
          id: n.id,
          at: calls.get(n.tool_call_id ?? "") ?? at,
          title:
            n.role === "tool"
              ? action + point
              : n.role === "assistant"
                ? "Assistant"
                : n.role === "user"
                  ? "User"
                  : "System",
          text:
            String(args.key ?? args.text ?? n.content ?? "").slice(0, 600) ||
            (n.tool_calls?.length ? "Requested " + n.tool_calls.map((t) => t.name).join(", ") : ""),
          audio: audio && hash.test(audio.asset) ? "/api/audit-assets/" + audio.asset : undefined,
          frame: frame && hash.test(frame.asset) ? "/api/audit-assets/" + frame.asset : undefined,
        },
      ];
    })
    .sort((a, b) => a.at - b.at);
}

// The API also returns UTC datetimes without a timezone. Date.parse treats those as local.
function spanTime(s: string) {
  return Date.parse(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(s) ? s : s + "Z");
}

export function spanEvents(spans: SpanOut[]): Event[] {
  return spans
    .map((s) => ({
      id: s.span_id,
      at: spanTime(s.start_time),
      title: s.name,
      text: [s.type, s.model_id, s.latency_ms != null ? Math.round(s.latency_ms) + " ms" : "", s.status_message]
        .filter(Boolean)
        .join(" · "),
    }))
    .filter((e) => Number.isFinite(e.at))
    .sort((a, b) => a.at - b.at);
}

const button = "rounded border border-line px-2 py-1 hover:bg-ink-800 focus-visible:outline-signal";
const paths = {
  Play: "M6 4l13 8-13 8z",
  Pause: "M6 5h3v14H6zm9 0h3v14h-3z",
  Previous: "M5 5v14M19 5L8 12l11 7z",
  Next: "M19 5v14M5 5l11 7-11 7z",
  Mute: "M3 9h4l5-4v14l-5-4H3zM16 8a6 6 0 010 8M19 5a10 10 0 010 14",
  Unmute: "M3 9h4l5-4v14l-5-4H3zM16 10l5 5m0-5l-5 5",
  "Full screen": "M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5",
  "Download MP4": "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
};

function Glyph({ name }: { name: keyof typeof paths }) {
  return (
    <svg
      aria-hidden="true"
      width="17"
      height="17"
      viewBox="0 0 24 24"
      fill={name === "Play" || name === "Pause" ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={paths[name]} />
    </svg>
  );
}

function Control({ name, onClick }: { name: keyof typeof paths; onClick: () => void }) {
  const primary = name === "Play" || name === "Pause";
  return (
    <button
      type="button"
      title={name}
      aria-label={name}
      onClick={onClick}
      className={
        "grid size-8 shrink-0 place-items-center rounded-full transition-colors focus-visible:outline-signal " +
        (primary ? "bg-signal text-ink-950 hover:opacity-85" : "text-fg hover:bg-hilite/10")
      }
    >
      <Glyph name={name} />
    </button>
  );
}

function Player({ clips, events, local = false }: { clips: Clip[]; events: Event[]; local?: boolean }) {
  const [index, setIndex] = useState(0);
  const [file, setFile] = useState<File>();
  const [url, setUrl] = useState("");
  const [offset, setOffset] = useState(0);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [rate, setRate] = useState(1);
  const [error, setError] = useState(false);
  const [screenshots, setScreenshots] = useState(false);
  const [muted, setMuted] = useState(false);
  const [volume, setVolume] = useState(1);
  const [blank, setBlank] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [selected, setSelected] = useState<string>();
  const video = useRef<HTMLVideoElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const clip = clips[index];
  const source = url || (clip && media(clip.asset));
  const start = (url ? events[0]?.at : clip?.start_ms) ?? events[0]?.at ?? 0;
  const rows = events.filter(
    (e) =>
      url ||
      !clip ||
      ((index === 0 || e.at >= start) && (!clips[index + 1] || e.at < clips[index + 1].start_ms)),
  );
  const poster = !url && clip ? rows.find((row) => row.frame && row.at >= start)?.frame : undefined;
  const seconds = (e: Event) => Math.max(0, (e.at - start) / 1000 + offset);
  const end = duration || (rows.length ? seconds(rows[rows.length - 1]) + 1 : 1);
  const current = rows.findLast((e) => seconds(e) <= time);
  const active = (selected ? rows.find((e) => e.id === selected) : undefined) ?? current;
  const image = rows.findLast((e) => e.frame && seconds(e) <= time)?.frame;
  const still = screenshots || (blank && time >= 2 && poster) ? image || poster : undefined;
  const togglePlayback = () => {
    const player = video.current;
    if (!player) return;
    if (player.paused) void player.play().catch(() => setPlaying(false));
    else player.pause();
  };
  useEffect(() => {
    if (!file) return;
    const object = URL.createObjectURL(file);
    setUrl(object);
    return () => URL.revokeObjectURL(object);
  }, [file]);
  useEffect(() => {
    setScreenshots(false);
    setBlank(false);
    setError(false);
    setTime(0);
    setDuration(0);
    setPlaying(false);
    setSelected(undefined);
  }, [source]);
  useEffect(() => {
    if (!playing || (source && !error)) return;
    const timer = setInterval(() => setTime((t) => Math.min(end, t + rate / 10)), 100);
    return () => clearInterval(timer);
  }, [playing, source, rate, end, error]);
  useEffect(() => {
    if ((!source || error) && time >= end) setPlaying(false);
  }, [time, end, source, error]);
  useEffect(() => {
    const node = list.current?.querySelector<HTMLElement>('[aria-current="step"]');
    if (node && list.current && playing)
      list.current.scrollTop = node.offsetTop - list.current.clientHeight / 3;
  }, [active?.id, playing]);
  const seek = (t: number, id?: string) => {
    const target = Math.min(end, Math.max(0, t));
    setSelected(id);
    setTime(target);
    if (video.current) {
      video.current.pause();
      video.current.currentTime = target;
    }
    setPlaying(false);
  };
  const advance = (delta: number) => {
    const row = rows[rows.findIndex((r) => r.id === active?.id) + delta];
    if (row) seek(seconds(row), row.id);
  };
  return (
    <section
      aria-label="Session replay"
      className="space-y-3 rounded-xl border border-line bg-ink-900 p-4 font-sans text-xs text-fg"
    >
      <div className="flex flex-wrap items-center gap-2">
        <strong className="text-sm font-semibold">Session replay</strong>
        {poster && !error && (
          <button
            className="ml-auto rounded-md px-2 py-1 text-fg-muted hover:bg-ink-800 hover:text-fg"
            aria-pressed={screenshots}
            onClick={() => setScreenshots(!screenshots)}
          >
            {screenshots ? "Show video" : "Use screenshots"}
          </button>
        )}
        {clips.length > 1 && (
          <select aria-label="Recording segment" value={index} onChange={(e) => setIndex(+e.target.value)}>
            {clips.map((c, i) => (
              <option value={i} key={c.asset}>
                Segment {i + 1}
              </option>
            ))}
          </select>
        )}
        {local && !clip && (
          <label className={button + " ml-auto cursor-pointer focus-within:ring-1"}>
            {file?.name || "Open local video"}
            <input
              className="sr-only"
              type="file"
              accept="video/mp4,video/webm"
              onChange={(e) => setFile(e.target.files?.[0])}
            />
          </label>
        )}
        {url && (
          <label>
            First event at{" "}
            <input
              aria-label="First event at seconds"
              className="w-16 rounded bg-ink-800 p-1"
              type="number"
              step=".1"
              value={offset}
              onChange={(e) => setOffset(+e.target.value)}
            />{" "}
            s
          </label>
        )}
        {clip && (
          <a
            className={
              (poster && !error ? "" : "ml-auto ") +
              "flex items-center gap-2 rounded-md px-2 py-1 text-fg-muted hover:bg-ink-800 hover:text-fg"
            }
            download={"session-" + (index + 1) + ".mp4"}
            href={source}
          >
            <Glyph name="Download MP4" /> Download MP4
          </a>
        )}
      </div>
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(235px,28%)]">
        <div className="min-w-0 space-y-2 fullscreen:flex fullscreen:flex-col fullscreen:justify-center fullscreen:bg-black fullscreen:p-4">
          {source && !error ? (
            <div className="relative aspect-[8/5] w-full max-h-[75vh] rounded bg-black">
              <video
                muted={muted}
                poster={poster}
                ref={video}
                key={source}
                className="h-full w-full rounded object-contain"
                playsInline
                preload="metadata"
                src={source}
                onError={() => {
                  setPlaying(false);
                  setError(true);
                }}
                onLoadedMetadata={(e) => {
                  setDuration(e.currentTarget.duration);
                  e.currentTarget.playbackRate = rate;
                  e.currentTarget.volume = volume;
                }}
                onPlaying={(e) => setBlank(blankDesktop(e.currentTarget))}
                onTimeUpdate={(e) => {
                  const player = e.currentTarget;
                  setTime(player.currentTime);
                  setBlank(!player.videoWidth || blankDesktop(player));
                }}
                onPlay={() => {
                  setPlaying(true);
                  setSelected(undefined);
                }}
                onPause={() => setPlaying(false)}
                onSeeking={(e) => {
                  if (selected && active && Math.abs(e.currentTarget.currentTime - seconds(active)) > 0.1)
                    setSelected(undefined);
                }}
              />
              <DesktopCanvas key={"canvas-" + source} video={video} />
              {(still || (poster && !playing && time === 0)) && (
                <img
                  src={still || poster}
                  alt="Desktop preview"
                  className="absolute inset-0 h-full w-full rounded object-contain"
                />
              )}
              <button
                type="button"
                aria-label={playing ? "Pause recording" : "Play recording"}
                className="absolute inset-0 w-full focus-visible:outline-signal"
                onClick={togglePlayback}
              />
              {still && (
                <span className="pointer-events-none absolute right-2 top-2 rounded bg-black/80 px-2 py-1 text-white">
                  Screenshot · {image ? "Last captured action" : "First capture"}
                </span>
              )}
              {blank && !still && (playing || time > 0 || !poster || selected) && (
                <span
                  role="status"
                  className="pointer-events-none absolute inset-0 grid place-items-center rounded bg-gradient-to-b from-ink-800 via-ink-900 to-transparent text-sm text-white"
                >
                  Desktop starting…
                </span>
              )}
            </div>
          ) : image ? (
            <img src={image} alt="Desktop at selected event" className="w-full rounded" />
          ) : (
            <div className="rounded bg-ink-800 p-4">
              <strong>{active?.title || "Waiting for first event"}</strong>
              <p className="mt-2 whitespace-pre-wrap break-words text-fg-muted">{active?.text}</p>
              {local && (
                <p className="mt-4 text-fg-muted">No recording attached. Local videos stay in this tab.</p>
              )}
            </div>
          )}
          {error && <p role="alert">Recording unavailable. You can still inspect the events below.</p>}
          <div className="relative flex h-5 items-center">
            <div className="pointer-events-none absolute inset-x-0 h-1 rounded-full bg-ink-600">
              <div
                className="h-full rounded-full bg-signal"
                style={{ width: Math.min(100, (time / end) * 100) + "%" }}
              />
              {rows
                .filter((e) => e.frame)
                .map((e) => (
                  <span
                    key={e.id}
                    className="absolute top-0 h-1 w-0.5 bg-ink-950/60"
                    style={{ left: Math.min(100, (seconds(e) / end) * 100) + "%" }}
                  />
                ))}
            </div>
            <input
              aria-label="Session timeline"
              className="relative h-5 w-full cursor-pointer appearance-none bg-transparent focus-visible:outline-signal [&::-webkit-slider-thumb]:size-3 [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:bg-signal [&::-moz-range-thumb]:bg-signal"
              type="range"
              step=".01"
              min={0}
              max={end}
              value={time}
              onChange={(e) => seek(+e.target.value)}
            />
          </div>
          <div className="flex flex-wrap items-center gap-1">
            <Control name="Previous" onClick={() => advance(-1)} />
            <Control
              name={playing ? "Pause" : "Play"}
              onClick={
                source && !error
                  ? togglePlayback
                  : () => {
                      if (time >= end) setTime(0);
                      setSelected(undefined);
                      setPlaying(!playing);
                    }
              }
            />
            <Control name="Next" onClick={() => advance(1)} />
            <span className="ml-1 tabular-nums">
              {clock(time)} <span className="text-fg-muted">/ {clock(end)}</span>
            </span>
            <div className="ml-auto flex items-center gap-1">
              {source && !error && (
                <>
                  <Control
                    name={muted || !volume ? "Unmute" : "Mute"}
                    onClick={() => {
                      if (!volume && video.current) {
                        video.current.volume = 1;
                        setVolume(1);
                      }
                      setMuted(!!volume && !muted);
                    }}
                  />
                  <input
                    aria-label="Recording volume"
                    type="range"
                    min={0}
                    max={1}
                    step={0.01}
                    className="mr-2 hidden h-1 w-14 cursor-pointer accent-signal sm:block"
                    value={muted ? 0 : volume}
                    onChange={(e) => {
                      const level = Number(e.target.value);
                      if (video.current) {
                        setMuted(false);
                        video.current.volume = level;
                      }
                      setVolume(level);
                    }}
                  />
                </>
              )}
              <select
                aria-label="Replay speed"
                className="cursor-pointer rounded-md bg-ink-900 p-1 text-fg"
                value={rate}
                onChange={(e) => {
                  setRate(+e.target.value);
                  if (video.current) video.current.playbackRate = +e.target.value;
                }}
              >
                {[0.25, 0.5, 1, 1.5, 2, 4, 8].map((v) => (
                  <option key={v} value={v}>
                    {v}×
                  </option>
                ))}
              </select>
              {source && !error && (
                <Control
                  name="Full screen"
                  onClick={() => {
                    if (document.fullscreenElement) void document.exitFullscreen();
                    else void video.current?.parentElement?.parentElement?.requestFullscreen?.();
                  }}
                />
              )}
            </div>
          </div>
        </div>
        <div className="relative min-w-0">
          <div className="flex min-h-0 flex-col gap-2 lg:absolute lg:inset-0">
            <div className="flex items-center justify-between px-2">
              <span className="font-semibold">Actions</span>
              <span className="tabular-nums text-fg-muted">{rows.length} events</span>
            </div>
            <div
              ref={list}
              className="relative max-h-72 min-w-0 space-y-1 overflow-y-auto rounded-lg lg:min-h-0 lg:max-h-none lg:flex-1"
              aria-label="Recorded actions"
            >
              {rows.map((e) => (
                <div key={e.id}>
                  <button
                    aria-current={active?.id === e.id ? "step" : undefined}
                    className={
                      "block w-full rounded-lg border-l-2 px-3 py-2.5 text-left " +
                      (active?.id === e.id
                        ? "border-signal bg-signal/10 text-signal"
                        : "border-transparent hover:bg-ink-800")
                    }
                    onClick={() => seek(seconds(e), e.id)}
                  >
                    <span className="float-right ml-2 text-[11px] tabular-nums text-fg-muted">
                      {clock(seconds(e))}
                    </span>
                    <strong className="font-medium capitalize">{e.title}</strong>
                    {e.text && !e.frame && (
                      <span
                        className={
                          "mt-1 block text-fg-muted " +
                          (active?.id === e.id ? "whitespace-pre-wrap break-words" : "truncate")
                        }
                        title={e.text}
                      >
                        {e.text}
                      </span>
                    )}
                  </button>
                  {e.audio && (
                    <details className="ml-3 text-fg-muted">
                      <summary className="cursor-pointer py-1 hover:text-fg">Source audio</summary>
                      <audio
                        aria-label="Source audio"
                        controls
                        preload="none"
                        className="h-9 w-full"
                        src={e.audio}
                      />
                    </details>
                  )}
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

export function AuditRecording({ data, live = false }: { data: RolloutDetail; live?: boolean }) {
  const clips = data.detail.recordings ?? [];
  const nodes = data.transcript.nodes;
  const events = useMemo(() => auditEvents(nodes), [nodes]);
  return (
    <>
      {data.detail.capture_failed && (
        <p role="status">Recording interrupted. Saved screenshots are available below.</p>
      )}
      {(!live || !!clips.length) && !!events.length && <Player clips={clips} events={events} />}
      {clips.length ? (
        <details>
          <summary className="cursor-pointer text-xs text-signal">Review individual screenshots</summary>
          <DesktopReplay nodes={nodes} live={live} />
        </details>
      ) : (
        <DesktopReplay nodes={nodes} live={live} />
      )}
    </>
  );
}

export function TraceRecording({ spans, expanded = false }: { spans: SpanOut[]; expanded?: boolean }) {
  const [open, setOpen] = useState(expanded);
  const [data, setData] = useState<RolloutDetail>();
  const [failed, setFailed] = useState(false);
  const desktop = spans.some((s) => desktopTool.test(s.name));
  const rollout = desktop
    ? spans
        .map((s) => s.metadata?.["tracely.metadata.rollout_id"] ?? s.metadata?.rollout_id)
        .find((id) => id && /^[a-f0-9-]{36}$/i.test(id))
    : undefined;
  const events = useMemo(() => spanEvents(spans), [spans]);
  const clips = useMemo(() => {
    const unique = new Map<string, Clip>();
    for (const { metadata: m } of spans) {
      const asset = m?.["tracely.metadata.replay_asset"] ?? m?.replay_asset;
      if (!asset || !hash.test(asset)) continue;
      const start = Number(m["tracely.metadata.replay_start_ms"] ?? m.replay_start_ms);
      unique.set(asset, { asset, start_ms: start || events[0]?.at || 0 });
    }
    return [...unique.values()].sort((a, b) => a.start_ms - b.start_ms);
  }, [spans, events]);
  useEffect(() => {
    if (!open || !rollout) return;
    const ctrl = new AbortController();
    setFailed(false);
    setData(undefined);
    fetch("/api/audit-rollouts/" + encodeURIComponent(rollout), { signal: ctrl.signal })
      .then((r) => {
        if (!r.ok) throw Error();
        return r.json();
      })
      .then((d) => {
        if (!ctrl.signal.aborted) setData(d);
      })
      .catch(() => {
        if (!ctrl.signal.aborted) setFailed(true);
      });
    return () => ctrl.abort();
  }, [open, rollout]);
  if (!desktop && !clips.length) return null; // a plain LLM/tool trace has no screen to replay

  return (
    <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="cursor-pointer py-1 text-sm font-medium text-signal hover:underline">
        Session replay · {rollout ? "Audit desktop" : clips.length ? "Recording" : "Trace timeline"}
      </summary>
      {open &&
        (rollout && !failed ? (
          data ? (
            <AuditRecording data={data} />
          ) : (
            <p>Loading replay…</p>
          )
        ) : (
          <Player events={events} clips={clips} local />
        ))}
    </details>
  );
}
