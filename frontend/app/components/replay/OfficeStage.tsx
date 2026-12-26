"use client";

import clsx from "clsx";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { alarmAt, breakPlan, librarySkills, narrate, phoneStateAt, poseAt, stationInfo, turnDigest, wallTools, type Bubble, type DeclaredTool, type StationInfo, type TurnDigest } from "./office";
import { useOfficeSounds, verdictJingle } from "./sounds";
import { IconActivity, IconBook, IconBolt, IconLayers, IconPlay, IconX } from "../icons";
import { OfficeCanvas } from "./fleet/OfficeCanvas";
import { accent, activity, speakerAt, studioLayout, type StudioPose } from "./fleet/frame";
import styles from "./fleet/office.module.css";
import { fmtMs, isContainer, isCustomer, OFFICE_PACING, orderActors, realMsAt, toPlayEvents, type PlayEvent, type ReplayActor, type ReplayEvent } from "./timeline";
import { usePlayClock } from "./useClock";
import { useHiddenTypes } from "../../lib/typePrefs";

type Declared = { name: string; description: string; tools: DeclaredTool[] };
type Payload = { actors: ReplayActor[]; events: ReplayEvent[]; declared: Declared[]; durationMs: number };

const SPEEDS = [0.5, 1, 2, 4];

export function OfficeStage({ threadId, src, verdict = null, shared = false }: {
  threadId: string;
  /** Replay payload URL override — the public share page passes its token-scoped endpoint. */
  src?: string;
  /** The conversation's eval verdict, for the end-of-recording finale. */
  verdict?: "PASS" | "FAIL" | null;
  /** Public share view: no links back into the authed app. */
  shared?: boolean;
}) {
  const [data, setData] = useState<Payload | null>(null);
  const [failed, setFailed] = useState(false);
  const [follow, setFollow] = useState(false);
  const [reduced, setReduced] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const [list, setList] = useState(false);
  const [ready, setReady] = useState(false);
  const [reset, setReset] = useState(0);
  const onReady = useCallback(() => setReady(true), []);
  const onFail = useCallback(() => setUnavailable(true), []);
  useEffect(() => {
    const pref = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setReduced(pref.matches);
    sync();
    pref.addEventListener("change", sync);
    setUnavailable(!window.WebGL2RenderingContext);
    return () => pref.removeEventListener("change", sync);
  }, []);
  const scene = !reduced && !unavailable && !list;
  const [sound, setSound] = useState(false);
  // The room, text view and roster share one inspector.
  const [selected, setSelected] = useState<{ k: "agent" | "skill" | "tool"; id: string } | null>(null);
  const inspector = useRef<HTMLElement>(null);
  const trigger = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (selected) inspector.current?.focus({ preventScroll: true });
  }, [selected]);
  const close = () => {
    setSelected(null);
    if (trigger.current?.isConnected) trigger.current.focus({ preventScroll: true });
    else inspector.current?.focus({ preventScroll: true });
  };
  const pick = (k: "agent" | "skill" | "tool", id: string) => {
    trigger.current = document.activeElement as HTMLElement;
    setSelected((cur) => (cur?.k === k && cur.id === id ? null : { k, id }));
  };

  useEffect(() => {
    let alive = true;
    fetch(src ?? `/api/session-replay?thread=${encodeURIComponent(threadId)}`, { cache: "no-store" })
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status));
        return r.json();
      })
      .then((d) => alive && setData({ actors: d.actors ?? [], events: d.events ?? [], declared: d.declared ?? [], durationMs: d.duration_ms ?? 0 }))
      .catch(() => {
        // a backend failure is NOT an empty office — say so instead of lying
        if (alive) {
          setFailed(true);
          setData({ actors: [], events: [], declared: [], durationMs: 0 });
        }
      });
    return () => { alive = false; };
  }, [threadId, src]);

  // The shared "filter step types" preference (table/timeline) applies here too: a hidden
  // span type never reaches the office. Asks are synthetic (type "") and can't be hidden.
  const { hidden: hiddenTypes, reset: resetTypes } = useHiddenTypes();
  const { events, total } = useMemo(
    () => toPlayEvents(
      (data?.events ?? []).filter((e) => !e.type || !hiddenTypes.has(e.type)),
      OFFICE_PACING,
    ),
    [data, hiddenTypes],
  );
  const actors = useMemo(() => orderActors(data?.actors ?? []), [data]);
  const durationMs = data?.durationMs ?? 0;
  const layout = useMemo(() => studioLayout(actors), [actors]);
  const skills = useMemo(() => librarySkills(events), [events]);
  const declaredTools = useMemo(
    () => (data?.declared ?? []).flatMap((d) => d.tools),
    [data],
  );
  const tools = useMemo(() => wallTools(events, declaredTools), [events, declaredTools]);
  const staff = useMemo(() => actors.filter((a) => !isCustomer(a)), [actors]);

  const turns = useMemo(() => turnDigest(events, actors), [events, actors]);

  const clock = usePlayClock(scene && !ready ? 0 : total, 0.5); // half rate: office scenes read better slow
  const t = Math.min(total, clock.t);
  useEffect(() => {
    if (reduced) clock.setPlaying(false);
  }, [reduced, clock.setPlaying]);

  const nameOf = useMemo(() => {
    const m = new Map(actors.map((a) => [a.id, a.name]));
    return (id: string) => m.get(id) ?? id;
  }, [actors]);

  const breaks = useMemo(() => {
    const spots = breakPlan(actors, events, t, layout);
    // The 3D lounge seats four. Additional idle agents wait at their own desks.
    let seated = 0;
    for (const id of spots.keys()) if (++seated > 4) spots.delete(id);
    return spots;
  }, [actors, events, t, layout]);
  const poses = useMemo(() => {
    const out = new Map<string, StudioPose>();
    actors.forEach((a, i) => {
      const pose = poseAt(a, events, t, layout, i, breaks.get(a.id) ?? null);
      const phone = phoneStateAt(a.id, events, t);
      // Flavor text in the pixel preview isn't recorded dialogue.
      const bubble = pose.at === "break" || phone === "ringing" ? null : pose.bubble;
      out.set(a.id, { ...pose, phone, bubble });
    });
    return out;
  }, [actors, events, t, layout, breaks]);
  const pongOn = useMemo(
    () => [...breaks.values()].filter((b) => b.kind.startsWith("pong")).length >= 2,
    [breaks],
  );

  const done = total > 0 && t >= total;
  const failures = staff.reduce((n, a) => n + a.errors, 0);
  const doneSign = failures > 0
    ? `Replay complete · ${failures} step${failures > 1 ? "s" : ""} failed`
    : "Replay complete";
  const alarm = alarmAt(events, t);
  const sign = alarm && !done
    ? `⚠ ${nameOf(alarm.actor)}: ${alarm.name} failed`
    : narrate(events, t, nameOf);

  // spend so far on the play clock. LLM spans carry the usage; when only the containers do
  // (some frameworks roll usage up to the root), count those instead — never both.
  const spendOnLeaves = useMemo(
    () => events.some((e) => !isContainer(e) && (e.tokens || e.cost)),
    [events],
  );
  const spend = useMemo(() => {
    let tok = 0;
    let usd = 0;
    for (const e of events) {
      if (e.pt + e.pdur > t || isContainer(e) !== !spendOnLeaves) continue;
      tok += e.tokens ?? 0;
      usd += e.cost ?? 0;
    }
    return { tok, usd };
  }, [events, t, spendOnLeaves]);

  const narrated = useMemo(() => {
    if (alarm && !done) return alarm;
    let cur: PlayEvent | undefined;
    let last: PlayEvent | undefined;
    for (const e of events) {
      if (e.pt > t) break;
      if (isContainer(e) && !e.delegate_to) continue;
      if (t < e.pt + e.pdur) {
        if (cur?.kind !== "ask") cur = e;
      } else if (!last || e.pt + e.pdur > last.pt + last.pdur) last = e;
    }
    return cur ?? last;
  }, [events, t, alarm, done]);
  // A trace recorded as one enclosing turn may only have an answer on that
  // envelope. Keep it attached to its author when playback stops.
  const lead = narrated?.actor ?? staff.find(a => poses.get(a.id)?.working)?.id
    ?? staff.find(a => poses.get(a.id)?.bubble)?.id;
  const handoff = narrated?.delegate_to && t < narrated.pt + narrated.pdur && !alarm
    ? `${nameOf(narrated.actor)} → ${nameOf(narrated.delegate_to)}`
    : null;
  const pose = lead ? poses.get(lead) : undefined;
  const bubble = pose?.bubble;
  const asking = pose?.action?.kind === "ask";
  // Keep the recorded return value even when the narration already names the tool.
  const detail = !done && lead && bubble && (handoff || asking || bubble.type === "chip" || !sign.includes(bubble.text));

  useOfficeSounds(events, t, sound);
  const jingled = useRef(false);
  useEffect(() => {
    if (!done || !verdict) { jingled.current = false; return; }
    if (sound && !jingled.current) verdictJingle(verdict);
    jingled.current = true;
  }, [done, verdict, sound]);

  if (!data) {
    return <div className="card grid h-[480px] place-items-center font-mono text-[12px] text-fg-muted">opening the office…</div>;
  }
  if (!events.length && data.events.length) {
    return <button className="btn-ghost" onClick={resetTypes}>All steps hidden · Show all types</button>;
  }
  if (!events.length) {
    return (
      <div className="card grid h-[320px] place-items-center text-center">
        <div>
          <p className="text-[15px] font-semibold">{failed ? "Couldn't load the conversation" : "The office is empty"}</p>
          <p className="mt-1 text-[13px] text-fg-muted">
            {failed ? "The replay endpoint answered with an error — try reloading." : "This conversation has no spans to act out."}
          </p>
        </div>
      </div>
    );
  }

  const sel = selected?.k === "agent" ? actors.find((a) => a.id === selected.id) : undefined;
  const thing = selected && selected.k !== "agent"
    ? stationInfo(selected.id, selected.k, events, declaredTools)
    : null;

  const time = fmtMs(realMsAt(events, t));
  return (
    <div className={clsx(styles.fleet, "space-y-4")}>
      {hiddenTypes.size > 0 && (
        <button onClick={resetTypes} className="btn-ghost" title={[...hiddenTypes].join(", ")}>
          {hiddenTypes.size} hidden step types · Show all
        </button>
      )}
      <div className={styles.layout}>
        <section aria-label="Fleet replay" data-theme="dark" className={clsx(styles.panel, "text-fg")}>
          <div className={styles.toolbar}>
            {!unavailable && !reduced && (
              <button aria-pressed={scene} onClick={() => setList(false)}>
                <IconLayers className="h-4 w-4" /> 3D office
              </button>
            )}
            <button aria-pressed={!scene} onClick={() => setList(true)}>
              <IconActivity className="h-4 w-4" /> Activity
            </button>
            {scene ? (
              <div className="ml-auto flex gap-1">
                <button aria-pressed={follow} onClick={() => setFollow(!follow)} title="Follow the action">
                  <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor">
                    <circle cx="8" cy="8" r="5.5"/><circle cx="8" cy="8" r="2"/><path d="M8 0v4m0 8v4M0 8h4m8 0h4"/>
                  </svg>
                  Follow
                </button>
                <button onClick={() => { setReset(r => r + 1); setFollow(false); }} title="Reset camera">Reset view</button>
              </div>
            ) : (reduced || unavailable) && (
              <span className="ml-auto text-xs text-fg-muted">{reduced ? "Reduced motion" : "3D unavailable"}</span>
            )}
          </div>

          {scene ? (
            <OfficeCanvas actors={actors} layout={layout} onPick={pick} skills={skills} tools={tools}
              onRead={id => {
                clock.setPlaying(false);
                if (sel?.id !== id) pick("agent", id);
                inspector.current?.scrollIntoView({ block: "nearest" });
              }}
              onReady={onReady} onFail={onFail} reset={reset}
              frame={{ poses, events, t, playing: clock.playing, speakerId: speakerAt(poses, lead, done),
                followId: follow ? lead : undefined,
                selectedId: sel?.id, alarmId: alarm?.actor, pong: pongOn }} />
          ) : (
            <div className={styles.activity}>
              {actors.map((a, i) => {
                const p = poses.get(a.id)!;
                return (
                  <button key={a.id} onClick={() => pick("agent", a.id)} aria-pressed={sel?.id === a.id}>
                    <span className="flex flex-wrap gap-2">
                      <b style={{ color: accent(a, i) }}>{a.name}</b>
                      <span className="text-fg-muted">{activity(p)}</span>
                    </span>
                    {p.bubble && <WordText bubble={p.bubble} />}
                  </button>
                );
              })}
            </div>
          )}

          <div className={styles.caption}>
            <div className="min-w-0 flex-1" role="status">
              <p className={clsx("truncate text-[13px] font-semibold", alarm && !done ? "text-fail" : "text-signal-soft")}
                title={done ? doneSign : sign}>{done ? doneSign : asking ? "Customer question" : handoff ?? sign}</p>
              {detail && (
                <p className="line-clamp-2 text-[12px] text-fg-muted" title={bubble.text}>
                  {handoff ? narrated?.say || "Handoff" : <>{!asking && `${nameOf(lead)} · `}<WordText bubble={bubble} /></>}
                </p>
              )}
            </div>
            {done && verdict && (
              <span className={clsx("text-xs font-semibold", verdict === "FAIL" ? "text-fail" : "text-ok")}>
                {shared ? `Evals ${verdict}` : (
                  <Link href={`/sessions/${encodeURIComponent(threadId)}/evals`} className="hover:underline">
                    Evals {verdict} →
                  </Link>
                )}
              </span>
            )}
            {(spend.tok > 0 || spend.usd > 0) && (
              <span className="text-right font-mono text-[11px] text-fg-muted" title="Completed steps">
                {spend.tok.toLocaleString()} tok
                {spend.usd > 0 && <span className="block text-warn">${spend.usd.toFixed(4)}</span>}
              </span>
            )}
          </div>
          <Scrubber events={events} total={total} t={t} onSeek={clock.seek} />
          <div className={styles.transport}>
            <button onClick={clock.toggle} className={styles.play}>
              {done ? "↺ Replay" : clock.playing ? "Ⅱ Pause" : <><IconPlay className="h-3.5 w-3.5" />Play</>}
            </button>
            <button onClick={clock.restart} aria-label="Restart" title="Restart">
              <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
                <path d="M2 2v5h5M2.3 7A6 6 0 1 1 3 12" />
              </svg>
            </button>
            <span className="font-mono text-[11px] text-fg-muted" title="Real trace time">{time} / {fmtMs(durationMs)}</span>
            <div className="ml-auto flex">
              {SPEEDS.map(s => (
                <button key={s} aria-pressed={clock.speed === s} onClick={() => clock.setSpeed(s)}>{s}×</button>
              ))}
            </div>
            <button aria-label="Sound" aria-pressed={sound} onClick={() => setSound(!sound)} title="Office sounds">
              <svg width="16" height="16" viewBox="0 0 16 16" stroke="currentColor" strokeWidth="1.4" fill="none">
                <path d="M1 6h3l4-3v10l-4-3H1Z" />
                <path d={sound ? "M10 5q3 3 0 6m2-8q5 5 0 10" : "m10 6 5 5m0-5-5 5"} />
              </svg>
              <span className={styles.soundText}>Sound</span>
            </button>
          </div>
        </section>

        <aside ref={inspector} aria-label="Fleet details" tabIndex={-1}
          onKeyDown={e => { if (e.key === "Escape") close(); }} className={clsx(styles.aside, "card flex flex-col overflow-hidden")}>
          {sel ? (
            <InspectCard color={accent(sel, actors.indexOf(sel))} actor={sel} pose={poses.get(sel.id) ?? null} events={events}
              declared={data.declared.find((d) => d.name.toLowerCase() === sel.name.toLowerCase())}
              onClose={close} />
          ) : thing ? (
            <StationCard info={thing} nameOf={nameOf} onClose={close} />
          ) : (
            <Roster actors={actors} poses={poses} onPick={pick} skills={skills} tools={tools} />
          )}
        </aside>
      </div>

      <Transcript turns={turns} t={t} nameOf={nameOf} onSeek={clock.seek} />

      <p className="text-[12px] text-fg-muted">
        {scene && "Drag to orbit. Select a robot or a name to inspect it. "}
        Replay compresses long pauses. The clock shows trace time.
        {!shared && (
          <>
            {" "}
            <Link href={`/sessions/${encodeURIComponent(threadId)}`} className="text-signal hover:underline">
              open the full conversation →
            </Link>
          </>
        )}
      </p>
    </div>
  );
}

/* ── the words, line by line ── */
function WordText({ bubble }: { bubble: Bubble }) {
  if (bubble.type === "error") return <span className="font-mono text-fail">! {bubble.text}</span>;
  if (bubble.type === "chip")
    return (
      <span className={clsx("font-mono", bubble.icon === "skill" ? "text-t_retriever" : bubble.icon === "call" ? "text-t_llm" : "text-t_tool")}>
        {bubble.icon === "skill" ? "◈" : bubble.icon === "call" ? "→" : "⚙"} {bubble.text}
        {bubble.sub && <span className="text-fg-muted"> → {bubble.sub}</span>}
      </span>
    );
  if (bubble.type === "thought") return <span className="italic text-t_think">{bubble.text}</span>;
  return <span>{bubble.text}</span>;
}

/* ── transcript: per turn, the question and every agent's last word ── */
function Transcript({ turns, t, nameOf, onSeek }: {
  turns: TurnDigest[]; t: number; nameOf: (id: string) => string; onSeek: (v: number) => void;
}) {
  if (!turns.length) return null;
  return (
    <div className="card overflow-hidden !p-0">
      <div className="border-b border-line px-4 py-2.5 font-mono text-[11px] uppercase tracking-wider text-fg-muted">
        transcript · {turns.length} turn{turns.length > 1 ? "s" : ""} · last word of every agent
      </div>
      <ol className="divide-y divide-line-soft">
        {turns.map((turn, i) => (
          <li key={turn.trace_id} className={clsx("transition-opacity duration-500", turn.pt > t && "opacity-40")}>
            <button onClick={() => onSeek(turn.pt)} title="jump to this turn"
              className="flex w-full items-start gap-3 px-4 py-2.5 text-left hover:bg-ink-800/40">
              <span className="mt-0.5 shrink-0 font-mono text-[10px] text-fg-muted">#{i + 1}</span>
              <div className="min-w-0 flex-1 space-y-1 text-[12px] leading-snug">
                <p className="flex gap-2">
                  <span className="w-[110px] shrink-0 truncate font-mono text-[10px] leading-[18px] text-warn">customer</span>
                  <span className="min-w-0 font-medium">{turn.ask || <span className="text-fg-muted">(no message recorded)</span>}</span>
                </p>
                {turn.words.map((w) => (
                  <p key={w.actor} className="flex gap-2">
                    <span className="w-[110px] shrink-0 truncate font-mono text-[10px] leading-[18px] text-fg-muted" title={nameOf(w.actor)}>
                      {nameOf(w.actor)}
                    </span>
                    <span className="min-w-0 text-fg"><WordText bubble={w.bubble} /></span>
                  </p>
                ))}
                {!turn.words.length && <p className="text-[11px] text-fg-muted">no agent said anything this turn</p>}
              </div>
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}

/* ── side panel: roster or inspect ── */
function Avatar({ color, size = 32 }: { color: string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" className="shrink-0">
      <path stroke={color} strokeWidth="2" d="M16 3v7"/>
      <circle cx="16" cy="4" r="2.4" fill={color}/>
      <rect x="1" y="13" width="30" height="10" rx="4" fill={color} />
      <rect x="4" y="8" width="24" height="20" rx="7" fill="#d8e3f1"/>
      <rect x="6" y="11" width="20" height="14" rx="5" fill="#162239"/>
      <path stroke={color} strokeWidth="3" strokeLinecap="round" d="M12 16v4m8-4v4"/>
    </svg>
  );
}

function Roster({ actors, poses, onPick, tools, skills }: {
  actors: ReplayActor[]; poses: Map<string, StudioPose>;
  onPick: (kind: "agent" | "skill" | "tool", id: string) => void;
  tools: ReturnType<typeof wallTools>; skills: string[];
}) {
  const count = actors.filter(a => !isCustomer(a)).length;
  return (
    <div className="overflow-y-auto">
      <h3 className="flex items-center justify-between border-b border-line px-4 py-3 text-sm font-semibold">
        Team <span className="font-mono text-xs text-fg-muted">{count} {count === 1 ? "agent" : "agents"}</span>
      </h3>
      <div className="space-y-1 p-2">
        {actors.map((a, i) => {
          const p = poses.get(a.id)!;
          return (
            <button key={a.id} onClick={() => onPick("agent", a.id)}
              className={clsx("flex w-full items-center gap-3 rounded-lg border px-2 py-2.5 text-left hover:border-signal/40",
                p.working ? "border-signal/20 bg-signal/5" : "border-transparent")}>
              <Avatar color={accent(a, i)} />
              <div className="min-w-0 flex-1">
                <p className="truncate text-[13px] font-semibold" title={a.name}>
                  {a.depth > 0 && <span className="text-fg-muted">└ </span>}{a.name}
                </p>
                <p className={clsx("truncate text-[11.5px]", p.working ? "text-signal" : "text-fg-muted")}
                  title={activity(p)}>{activity(p)}</p>
                {p.bubble && (
                  <p className="truncate text-[11.5px] text-fg-muted" title={p.bubble.text}>
                    <WordText bubble={p.bubble} />
                  </p>
                )}
              </div>
              {a.errors > 0 && <span className="font-mono text-xs text-fail">{a.errors}!</span>}
            </button>
          );
        })}
      </div>
      {(["skill", "tool"] as const).map(kind => {
        const items = kind === "skill" ? skills.map(name => ({ name, used: true })) : tools;
        if (!items.length) return null;
        return (
          <section key={kind} className="border-t border-line p-4">
            <h3 className="mb-2 flex items-center gap-2 text-[13px] font-semibold">
              {kind === "skill" ? <><IconBook className="h-4 w-4 text-t_retriever" />Library</>
                : <><IconBolt className="h-4 w-4 text-t_tool" />Tools</>}
            </h3>
            <div className="flex flex-wrap gap-1.5">
              {items.map(({ name, used }) => (
                <button key={name} onClick={() => onPick(kind, name)}
                  className={clsx("max-w-full rounded-md border border-line-bright px-2 py-1 font-mono text-[11px] hover:border-signal",
                    !used ? "text-fg-muted" : kind === "skill" ? "text-t_retriever" : "text-t_tool")}>
                  {name}
                </button>
              ))}
            </div>
          </section>
        );
      })}
    </div>
  );
}

function InspectCard({ color, actor, pose, events, declared, onClose }: {
  color: string; actor: ReplayActor; pose: StudioPose | null; events: PlayEvent[]; declared?: Declared; onClose: () => void;
}) {
  const mine = events.filter((e) => e.actor === actor.id);
  const models = [...new Set(mine.map((e) => e.model).filter(Boolean))];
  const leaves = mine.filter(e => !isContainer(e));
  const work = leaves.some(e => e.tokens || e.cost) ? leaves : mine.filter(isContainer);
  const tokSum = work.reduce((n, e) => n + (e.tokens ?? 0), 0);
  const usdSum = work.reduce((n, e) => n + (e.cost ?? 0), 0);
  const toolCounts = new Map<string, number>();
  for (const e of mine) if (e.kind === "tool" || e.kind === "skill") toolCounts.set(e.name, (toolCounts.get(e.name) ?? 0) + 1);
  return (
    <>
      <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
        <span className="font-mono text-[11px] uppercase tracking-wider text-fg-muted">personnel file</span>
        <button onClick={onClose} aria-label="Close details" className="text-fg-muted hover:text-fg"><IconX className="h-5 w-5" /></button>
      </div>
      <div className="flex-1 overflow-y-auto p-4">
        <div className="mx-auto w-16 rounded-lg border border-line bg-ink-800 p-2">
          <Avatar color={color} size={48} />
        </div>
        <p className="mt-2 text-center text-[15px] font-bold">{actor.name}</p>
        <p className="text-center font-mono text-[9.5px] uppercase tracking-wider text-fg-muted">
          {isCustomer(actor) ? "the person this office works for" : actor.kind === "subagent" ? "sub-agent" : "agent"}
        </p>
        {pose?.bubble && (
          <p className="mt-3 rounded-lg border border-line-soft bg-ink-800/60 p-2.5 text-[11.5px] leading-relaxed text-fg">
            <span className="mb-1 block font-mono text-[9.5px] uppercase tracking-wider text-fg-muted">
              {isCustomer(actor) ? "asked" : pose.working ? "now" : "last word"}
            </span>
            <WordText bubble={pose.bubble} />
          </p>
        )}
        {declared?.description && (
          <p className="mt-3 rounded-lg border border-line-soft bg-ink-800/60 p-2.5 text-[11.5px] leading-relaxed text-fg-muted">
            {declared.description}
          </p>
        )}
        <dl className="mt-3 space-y-1.5 font-mono text-[10.5px]">
          <Row k="status" v={pose?.working ? "● working" : "idle"} accent={pose?.working ? "text-ok" : "text-fg-muted"} />
          <Row k="now" v={pose?.action ? pose.action.name : "—"} />
          <Row k="wraps" v={models.join(", ") || "—"} />
          <Row k="steps" v={String(actor.events)} />
          {tokSum > 0 && <Row k="tokens" v={tokSum.toLocaleString()} />}
          {usdSum > 0 && <Row k="cost" v={`$${usdSum.toFixed(4)}`} />}
          {actor.errors > 0 && <Row k="failures" v={String(actor.errors)} accent="text-fail" />}
        </dl>
        {(declared?.tools.length || toolCounts.size) ? (
          <div className="mt-3">
            <p className="mb-1 font-mono text-[9.5px] uppercase tracking-wider text-fg-muted">tools</p>
            <div className="flex flex-wrap gap-1">
              {[...new Set([...(declared?.tools ?? []).map((d) => d.name), ...toolCounts.keys()])].map((tl) => (
                <span key={tl} className={clsx("rounded border px-1.5 py-0.5 font-mono text-[9.5px]",
                  toolCounts.has(tl) ? "border-t_tool/40 bg-t_tool/10 text-t_tool" : "border-line text-fg-muted")}>
                  {tl}{toolCounts.has(tl) ? ` ×${toolCounts.get(tl)}` : ""}
                </span>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    </>
  );
}

/* ── side panel: a thing instead of a person (a book, a tool) ── */
function StationCard({ info, nameOf, onClose }: {
  info: StationInfo; nameOf: (id: string) => string; onClose: () => void;
}) {
  const skill = info.kind === "skill";
  return (
    <>
      <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
        <span className="font-mono text-[11px] uppercase tracking-wider text-fg-muted">
          {skill ? "library card" : "tool sheet"}
        </span>
        <button onClick={onClose} aria-label="Close details" className="text-fg-muted hover:text-fg"><IconX className="h-5 w-5" /></button>
      </div>
      <div className="flex-1 overflow-y-auto p-4">
        <div className={clsx("mx-auto grid h-14 w-14 place-items-center rounded-lg border text-[22px]",
          skill ? "border-t_retriever/40 bg-t_retriever/10 text-t_retriever" : "border-t_tool/40 bg-t_tool/10 text-t_tool")}>
          {skill ? "◈" : "⚙"}
        </div>
        <p className="mt-2 break-words text-center font-mono text-[13.5px] font-bold">{info.name}</p>
        <p className="text-center font-mono text-[9.5px] uppercase tracking-wider text-fg-muted">
          {skill ? "skill · read at the library" : "tool · run at the wall"}
        </p>
        <p className="mt-3 rounded-lg border border-line-soft bg-ink-800/60 p-2.5 text-[11.5px] leading-relaxed text-fg-muted"
          title={info.description}>
          {info.description
            ? <span className="block">{info.description}</span>
            : <span className="text-fg-muted">no description declared for this {info.kind}.</span>}
        </p>
        <dl className="mt-3 space-y-1.5 font-mono text-[10.5px]">
          <Row k="runs" v={info.runs ? `${info.runs}×` : "never in this conversation"}
            accent={info.runs ? undefined : "text-fg-muted"} />
          <Row k="used by" v={info.by.map(nameOf).join(", ") || "—"} />
          {info.failures > 0 && <Row k="failures" v={String(info.failures)} accent="text-fail" />}
        </dl>
        {info.lastResult && info.lastResult !== info.description && (
          <div className="mt-3">
            <p className="mb-1 font-mono text-[9.5px] uppercase tracking-wider text-fg-muted">last result</p>
            <p className="rounded-lg border border-line-soft bg-ink-800/60 p-2.5 font-mono text-[10.5px] leading-relaxed text-fg-muted"
              title={info.lastResult}>
              {info.lastResult}
            </p>
          </div>
        )}
      </div>
    </>
  );
}

function Row({ k, v, accent }: { k: string; v: string; accent?: string }) {
  return (
    <div className="flex justify-between gap-3 border-b border-dashed border-line-soft pb-1">
      <dt className="uppercase tracking-wider text-fg-muted">{k}</dt>
      <dd className={clsx("truncate text-right", accent ?? "text-fg")}>{v}</dd>
    </div>
  );
}

/* ── bottom scrubber with event ticks ── */
function Scrubber({ events, total, t, onSeek }: {
  events: PlayEvent[]; total: number; t: number; onSeek: (v: number) => void;
}) {
  // The tick layer is static per script — rebuilding every event marker on each 25fps commit
  // was pure reconciliation waste. Only the fill + playhead follow `t`.
  const ticks = useMemo(
    () =>
      events
        .filter((e) => !isContainer(e))
        .map((e) => (
          <span key={`${e.trace_id}:${e.span_id}`}
            className="absolute top-1/2 h-3 w-[3px] -translate-y-1/2 rounded-full opacity-80"
            style={{
              left: `${(e.pt / total) * 100}%`,
              background: e.status === "error" ? "#fb7185" : e.delegate_to ? "#7df0ff" : "#39435c",
            }} />
        )),
    [events, total],
  );
  return (
    <div className={styles.track}>
      <div className="absolute top-1/2 h-[3px] -translate-y-1/2 bg-signal" style={{ width: `${(t / total) * 100}%` }} />
      {ticks}
      <input aria-label="Seek replay" type="range" min={0} max={total} step="any" value={t}
        aria-valuetext={fmtMs(realMsAt(events, t))} onChange={e => onSeek(e.currentTarget.valueAsNumber)} />
    </div>
  );
}
