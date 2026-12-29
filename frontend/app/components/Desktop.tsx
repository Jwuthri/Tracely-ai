"use client";

import { WatchLink } from "./WatchLink";
import { LiveStream } from "./LiveStream";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

const button = "rounded-md border border-line bg-ink-800 px-3 py-1.5 text-xs font-medium transition-colors hover:border-signal/60 hover:bg-ink-700 disabled:opacity-40";
const inputStyle = "min-w-0 flex-1 rounded-md border border-line bg-ink px-3 py-1.5 text-sm outline-none focus:border-signal";
type Input = { action: string; [field: string]: string | number };
type Point = { x: number; y: number };

export function point(e: { clientX: number; clientY: number; currentTarget: HTMLElement }): Point {
  const rect = e.currentTarget.getBoundingClientRect();
  return {
    x: Math.max(0, Math.min(1279, Math.floor((e.clientX - rect.left) * 1280 / rect.width))),
    y: Math.max(0, Math.min(799, Math.floor((e.clientY - rect.top) * 800 / rect.height))),
  };
}

const keys: Record<string, string> = {
  Enter: "Return", Backspace: "BackSpace", ArrowUp: "Up", ArrowDown: "Down",
  ArrowLeft: "Left", ArrowRight: "Right", PageUp: "Prior", PageDown: "Next", " ": "space",
};

export function Desktop({ available, network }: { available: boolean; network: boolean }) {
  const [screen, setScreen] = useState("");
  const [error, setError] = useState("");
  const [online, setOnline] = useState(false);
  const [live, setLive] = useState(true);
  const [busy, setBusy] = useState(false);
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [history, setHistory] = useState<{ label: string; src: string }[]>([]);
  const [preview, setPreview] = useState("");
  const session = useRef("");
  const down = useRef<Point | null>(null);
  const queue = useRef<Input[]>([]);
  const running = useRef(false);
  const click = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const hover = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const captures = useRef(0);
  const display = useRef<HTMLImageElement>(null);

  async function send(input: Input, poll = false) {
    if (running.current) {
      const last = queue.current.at(-1);
      if (input.action === "type" && last?.action === "type" && String(last.text).length + String(input.text).length <= 4000) {
        last.text = String(last.text) + input.text;
      } else if (!poll && queue.current.length < 50) queue.current.push(input);
      return;
    }
    const op = ["start", "stop"].includes(input.action) ? input.action : "input";
    if (op !== "start" && !session.current) return;
    running.current = true;
    if (!poll) setBusy(true);
    try {
      const r = await fetch("/api/desktop", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ op, ...(streaming && live && !preview && op === "input" && input.action !== "screenshot" ? { frame: false } : {}), session: session.current || undefined,
          network: online ? "allowlist" : "none", input: op === "input" ? input : undefined }),
      });
      const d = await r.json();
      if (d.stopped || d.expired) {
        session.current = ""; setFallback(false);
        setScreen(""); setPreview(""); setHistory([]); queue.current = [];
      }
      if (!r.ok || d.error) throw new Error(d.error || (typeof d.detail === "string" ? d.detail : "Invalid desktop action."));
      setError("");
      if (d.png) {
        session.current = d.session;
        setOnline(d.network === "allowlist");
        const src = "data:image/png;base64," + d.png;
        setScreen(src);
        if (!poll && input.action === "screenshot") {
          const label = "Capture " + ++captures.current;
          const image = new Image();
          image.src = src;
          await image.decode();
          const canvas = document.createElement("canvas");
          canvas.width = 640;
          canvas.height = 400;
          canvas.getContext("2d")!.drawImage(image, 0, 0, 640, 400);
          const compact = canvas.toDataURL("image/jpeg", 0.45);
          setHistory(old => [{ label, src: compact }, ...old.slice(0, 19)]);
        }
      }
    } catch (err) {
      queue.current = [];
      setLive(false);
      setError(err instanceof Error ? err.message : "Desktop unavailable.");
    } finally {
      running.current = false;
      setBusy(false);
      const next = queue.current.shift();
      if (next) void send(next);
    }
  }

  const [fallback, setFallback] = useState(false);
  const useSnapshots = useCallback(() => setFallback(true), []);
  const [streaming, setStreaming] = useState(false);
  const active = !!screen;
  useEffect(() => {
    if (!active || !live || preview || !fallback) return;
    const timer = setInterval(() => {
      if (!document.hidden) void send({ action: "screenshot" }, true);
    }, 1000);
    return () => clearInterval(timer);
  }, [active, live, preview, online, fallback]);
  useEffect(() => () => { clearTimeout(click.current); clearTimeout(hover.current); queue.current = []; }, []);

  function release(e: PointerEvent<HTMLImageElement>) {
    const start = down.current;
    down.current = null;
    if (!start || preview) return;
    const end = point(e);
    if (Math.hypot(start.x - end.x, start.y - end.y) > 5) {
      void send({ action: "drag", ...start, end_x: end.x, end_y: end.y });
    } else if (e.button === 2) {
      void send({ action: "right_click", ...end });
    } else if (click.current) {
      clearTimeout(click.current); click.current = undefined;
      void send({ action: "double_click", ...end });
    } else {
      click.current = setTimeout(() => {
        click.current = undefined;
        void send({ action: "click", ...end });
      }, 240);
    }
  }

  function liveFrame() {
    const video = display.current?.parentElement?.querySelector("video");
    if (!video?.videoWidth || video.readyState < 2) return screen;
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d")!.drawImage(video, 0, 0);
    return canvas.toDataURL();
  }

  function keyboard(e: KeyboardEvent) {
    if (preview || ["Shift", "Control", "Meta", "Alt"].includes(e.key)) return;
    if (e.key === "Escape") { display.current?.blur(); return; }
    if (e.key === "Tab" && e.shiftKey) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      void send({ action: "type", text: e.key });
      return;
    }
    const key = [e.ctrlKey || e.metaKey ? "ctrl" : "", e.altKey ? "alt" : "",
      e.shiftKey ? "shift" : "", keys[e.key] || e.key].filter(Boolean).join("+");
    void send({ action: "key", key });
  }

  return <section className="space-y-4 text-fg">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div><div className="flex flex-wrap items-center gap-x-3"><h1 className="text-2xl font-semibold tracking-tight">Sandbox desktop</h1><WatchLink /></div>
        <p className="mt-1 text-sm text-fg-muted">Disposable Linux workspace · 1280 × 800 · {online ? "Allowlisted web" : "Offline"}</p>
      </div>
      {active && <div className="flex flex-wrap gap-2">
        <button className={button} onClick={() => { if (streaming) setScreen(liveFrame()); setPreview(""); setLive(!live); }}>{live ? "Pause live view" : "Resume live view"}</button>
        <button className={button} onClick={() => { setPreview(""); void send({ action: "screenshot" }); }}>Capture</button>
        <button className={button} onClick={() => { display.current?.focus(); void display.current?.parentElement?.requestFullscreen?.(); }}>Full screen</button>
        <a className={button} href={preview || screen} onClick={e => { if (streaming) e.currentTarget.href = liveFrame(); }} download={preview ? "capture.jpg" : "desktop.png"}>{preview ? "Save JPG" : "Save PNG"}</a>
        <button className={button + " text-fail"} disabled={busy} onClick={() => {
          if (confirm("End this desktop and delete its files?")) void send({ action: "stop" });
        }}>End session</button>
      </div>}
    </header>
    {error && <p role="alert" className="text-sm text-fail">{error}</p>}
    {!active ? <div className="space-y-4 rounded-xl border border-line bg-ink-900 p-8">
      <h2 className="text-lg font-medium">Open a private desktop</h2>
      <p className="max-w-xl text-sm text-fg-muted">Work with Firefox, a text editor, files, a calculator and a terminal. Start resumes your existing session until it expires. Save your work before ending it.</p>
      {network && <label className="block text-sm"><input type="checkbox" checked={online} onChange={e => setOnline(e.target.checked)} /> Allow web access to approved sites for a new session</label>}
      {available ? <button className={button + " text-signal"} disabled={busy} onClick={() => { setLive(true); void send({ action: "start" }); }}>{busy ? "Opening…" : "Start desktop"}</button>
        : <p className="text-sm text-warn">Docker sandbox disabled. Build the sandbox image and enable the sandbox worker to use this desktop.</p>}
    </div> : <>
      <fieldset disabled={!!preview} className="flex flex-wrap items-center gap-2">
        {["browser", "editor", "files", "terminal", "calculator"].map(app =>
          <button key={app} className={button + " capitalize"} onClick={() => void send({ action: "launch", app })}>{app}</button>)}
        <form className="flex min-w-56 flex-1 gap-2" onSubmit={e => { e.preventDefault(); void send({ action: "browse", url }); }}>
          <input required type="url" pattern="https?://.+" aria-label="Browser URL" className={inputStyle} placeholder="http://localhost:8000" value={url} onChange={e => setUrl(e.target.value)} />
          <button className={button}>Go</button>
        </form>
      </fieldset>
      <div className={history.length ? "grid gap-3 xl:grid-cols-[1fr_160px]" : ""}>
        <div>
          <div className="relative rounded-lg focus-within:outline-2 focus-within:outline-signal">
          {live && !preview && !fallback && <LiveStream session={session.current} onFallback={useSnapshots} onReady={setStreaming} />}
          <img ref={display} draggable={false} tabIndex={preview ? -1 : 0} alt="Sandbox screen" src={preview || screen}
            className={`relative aspect-[8/5] w-full touch-none rounded-lg border border-line in-[:fullscreen]:h-full ${streaming && live && !preview ? "opacity-0" : ""}`}
            onContextMenu={e => e.preventDefault()} onKeyDown={keyboard}
            onPointerMove={e => {
              clearTimeout(hover.current);
              if (down.current || preview || e.pointerType !== "mouse" || document.activeElement !== e.currentTarget) return;
              const target = point(e);
              hover.current = setTimeout(() => { if (!running.current) void send({ action: "move", ...target }); }, 350);
            }}
            onPointerLeave={() => clearTimeout(hover.current)}
            onPointerDown={e => { clearTimeout(hover.current); e.currentTarget.focus(); e.currentTarget.setPointerCapture(e.pointerId); down.current = point(e); }}
            onPointerUp={release} onPointerCancel={() => { down.current = null; }}
            onWheel={e => { if (!preview && display.current === document.activeElement && !running.current)
              void send({ action: "scroll", ...point(e), steps: e.deltaY > 0 ? 3 : -3 }); }} />
          </div>
          <p className="mt-2 text-xs text-fg-muted" aria-live="polite">{preview ? "Reviewing a capture" : busy ? "Working…" : live ? fallback ? "Snapshots" : "Live" : "Refresh paused"} · Click the screen to type, drag or scroll. Escape releases focus.</p>
        </div>
        {history.length > 0 && <aside aria-label="Manual captures" className="flex max-h-[560px] gap-2 overflow-auto xl:flex-col">
          <button className={button + " shrink-0 text-signal"} onClick={() => setPreview("")}>Current screen</button>
          {history.map(({src,label}) => <button key={label} className={button + " shrink-0 text-left capitalize"} onClick={() => setPreview(src)}>
            <img alt="" src={src} className="mb-1 w-24 rounded xl:w-full" />{label}
          </button>)}
        </aside>}
      </div>
      <fieldset disabled={!!preview} className="flex flex-wrap gap-2">
        <form className="flex min-w-56 flex-1 gap-2" onSubmit={e => { e.preventDefault(); void send({ action: "type", text }); setText(""); }}>
          <input required maxLength={4000} className={inputStyle} aria-label="Paste text" placeholder="Paste text into the active window" value={text} onChange={e => setText(e.target.value)} />
          <button className={button}>Paste</button>
        </form>
        {["Return", "Escape", "alt+Tab", "ctrl+l", "ctrl+s", "alt+F4"].map(key =>
          <button key={key} className={button} onClick={() => void send({ action: "key", key })}>{key}</button>)}
      </fieldset>
    </>}
  </section>;
}
