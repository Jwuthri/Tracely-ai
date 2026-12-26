import { useEffect, useMemo, useRef, useState } from "react";
import { IconBolt, IconBook, IconX } from "../../icons";
import type { OfficeLayout } from "../office";
import type { ReplayActor } from "../timeline";
import { accent, activity, type Frame } from "./frame";
import type { createOffice } from "./render";
import styles from "./office.module.css";

export function OfficeCanvas({ actors, layout, frame, onPick, onRead, skills, tools, onReady, onFail, reset }: {
  actors: ReplayActor[];
  layout: OfficeLayout;
  frame: Frame;
  skills: string[];
  tools: { name: string; used: boolean }[];
  onPick: (kind: "agent" | "skill" | "tool", id: string) => void;
  onRead: (id: string) => void;
  onReady: () => void;
  onFail: () => void;
  reset: number;
}) {
  const names = useMemo(() => tools.map(tool => tool.name), [tools]);
  const canvas = useRef<HTMLCanvasElement>(null);
  const labels = useRef(new Map<string, HTMLButtonElement>());
  const stations = useRef(new Map<string, HTMLButtonElement>());
  const [menu, setMenu] = useState<"skill" | "tool" | null>(null);
  const renderer = useRef<ReturnType<typeof createOffice> | null>(null);
  const latest = useRef(frame);
  const drag = useRef<{ x: number; y: number } | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    latest.current = frame;
    renderer.current?.update(frame);
  }, [frame]);

  useEffect(() => { renderer.current?.reset(); }, [reset]);
  useEffect(() => {
    const el = canvas.current!;
    let alive = true;
    el.addEventListener("webglcontextlost", onFail);
    void import("./render").then(({ createOffice }) => {
      if (!alive) return;
      renderer.current = createOffice(el, actors, layout, labels.current, stations.current, onFail);
      renderer.current.update(latest.current);
      setReady(true);
      onReady();
    }).catch(() => { if (alive) onFail(); });
    return () => {
      alive = false;
      el.removeEventListener("webglcontextlost", onFail);
      renderer.current?.dispose();
      renderer.current = null;
    };
  }, [actors, layout, onFail, onReady]);

  return (
    <div className={styles.world} onKeyDown={e => {
      if (e.key === "Escape" && menu) {
        stations.current.get(menu)?.focus();
        setMenu(null);
      }
    }}>
      <canvas ref={canvas} tabIndex={0} aria-label="3D office. Drag or use arrow keys to rotate. Home resets the camera."
        onPointerDown={e => {
          setMenu(null);
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = { x: e.clientX, y: e.clientY };
        }}
        onLostPointerCapture={() => { drag.current = null; }}
        onPointerMove={e => {
          if (!drag.current) return;
          renderer.current?.orbit(e.clientX - drag.current.x, e.clientY - drag.current.y);
          drag.current = { x: e.clientX, y: e.clientY };
        }}
        onKeyDown={e => {
          if (e.key === "Home") renderer.current?.reset();
          else if (e.key === "ArrowLeft") renderer.current?.orbit(-24, 0);
          else if (e.key === "ArrowRight") renderer.current?.orbit(24, 0);
          else if (e.key === "ArrowUp") renderer.current?.orbit(0, 18);
          else if (e.key === "ArrowDown") renderer.current?.orbit(0, -18);
          else return;
          e.preventDefault();
        }} />
      {!ready && <p className="absolute inset-0 grid place-items-center text-sm text-fg-muted">Lighting the office…</p>}
      {ready && (["skill", "tool"] as const).map(kind => {
        const skill = kind === "skill";
        const items = skill ? skills : names;
        if (!items.length) return null;
        const active = actors.some(a => frame.poses.get(a.id)?.at === (skill ? "library" : "tools"));
        const Icon = skill ? IconBook : IconBolt;
        return (
          <div key={kind}>
            <button className={styles.station} aria-expanded={menu === kind} data-active={active}
              ref={el => { if (el) stations.current.set(kind, el); else stations.current.delete(kind); }}
              aria-label={skill ? "Library skills" : "Tool rack"}
              title={skill ? "Library skills" : "Tool rack"}
              style={{ color: skill ? "#dcb7ff" : "#ffc086" }}
              onClick={() => setMenu(menu === kind ? null : kind)}>
              <Icon className="h-4 w-4" />
            </button>
            {menu === kind && (
              <div className={styles.catalog} style={skill ? { left: 12 } : { right: 12 }}>
                <div className="flex items-center justify-between border-b border-line px-3 py-2 text-sm font-semibold">
                  {skill ? "Library" : "Tools"}
                  <button aria-label="Close catalog" onClick={() => setMenu(null)}><IconX className="h-4 w-4" /></button>
                </div>
                {items.map(name => (
                  <button key={name} className="block w-full px-3 py-2 text-left font-mono text-xs hover:bg-ink-600"
                    onClick={() => { onPick(kind, name); setMenu(null); }}>{name}</button>
                ))}
              </div>
            )}
          </div>
        );
      })}
      {actors.map((actor, i) => {
        const p = frame.poses.get(actor.id)!;
        const speaking = actor.id === frame.speakerId;
        const active = speaking || actor.id === frame.selectedId || p.working;
        const tint = actor.id === frame.alarmId ? "#ff91a1" : accent(actor, i);
        const b = p.bubble;
        const text = b ? b.text + (b.type === "chip" && b.sub ? " → " + b.sub : "") : "";
        return (
          <button key={actor.id} ref={el => {
            if (el) labels.current.set(actor.id, el);
            else labels.current.delete(actor.id);
          }} className={styles.tag} data-active={active} data-speaking={speaking}
            style={{ color: tint, visibility: ready ? "visible" : "hidden" }}
            aria-pressed={actor.id === frame.selectedId}
            aria-label={`Inspect ${actor.name}, ${activity(p)}`}
            title={speaking ? "Pause and read the full message" : `${actor.name} · ${activity(p)}\n${text}`}
            onClick={e => {
              setMenu(null);
              if (speaking && (e.detail === 0 || (e.target as Element).closest("[data-kind]"))) onRead(actor.id);
              else onPick("agent", actor.id);
            }}>
            <span className={styles.name}>{actor.name}</span>
            {speaking && b && (
              <span className={styles.bubble} data-kind={b.type} aria-hidden="true">
                <span dir="auto">{b.text}</span>
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
