"use client";

import { useEffect, useState } from "react";

type Video = { asset: string; bytes: number; created: string };
type Storage = {
  bytes: number;
  recordings: number;
  frames: number;
  assets: number;
  retention_days: number | null;
  videos: Video[];
  audits: {
    id: string;
    name: string;
    bytes: number;
    recordings: (Video & { run: string; rollout: string })[];
  }[];
};
const endpoint = "/api/project/replay-storage";
function size(n: number) {
  const i = Math.min(4, Math.floor(Math.log(Math.max(1, n)) / Math.log(1024)));
  return (
    (n / 1024 ** i).toLocaleString(undefined, { maximumFractionDigits: 2 }) +
    " " +
    ["B", "KiB", "MiB", "GiB", "TiB"][i]
  );
}

export function ReplayStorage({ admin }: { admin: boolean }) {
  const [data, setData] = useState<Storage>();
  const [days, setDays] = useState(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  async function refresh() {
    setBusy(true);
    setMessage("");
    try {
      const r = await fetch(endpoint, { cache: "no-store" });
      if (!r.ok) throw Error();
      const d = await r.json();
      setData(d);
      setDays(d.retention_days ?? 0);
    } catch {
      setMessage("Storage inventory unavailable. Try refreshing.");
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    void refresh();
  }, []);
  async function save() {
    if (
      days &&
      !confirm(
        `Permanently delete eligible recordings and desktop frames older than ${days} days on the next nightly sweep? This includes existing media.`,
      )
    )
      return;
    setBusy(true);
    setMessage("");
    try {
      const r = await fetch(endpoint, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ days: days || null }),
      });
      if (!r.ok) throw Error();
      setData((old) => old && { ...old, retention_days: days || null });
      setMessage("Retention saved.");
    } catch {
      setMessage("Could not save retention. Try again.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section id="replay-storage" className="card space-y-4 p-5 text-[13px]">
      <div className="flex items-center justify-between">
        <h2 className="text-[15px] font-semibold">Replay storage</h2>
        <button disabled={busy} className="text-signal disabled:opacity-50" onClick={refresh}>
          {busy ? "Working…" : "Refresh"}
        </button>
      </div>
      {data && (
        <>
          <div className="flex h-2 overflow-hidden rounded bg-ink-800" aria-hidden>
            {(
              [
                ["bg-signal", data.recordings],
                ["bg-info", data.frames],
                ["bg-fg-muted", data.assets],
              ] as const
            ).map(([color, value]) => (
              <div key={color} className={color} style={{ width: (value / (data.bytes || 1)) * 100 + "%" }} />
            ))}
          </div>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            {(
              [
                ["Workspace media", data.bytes, ""],
                ["Recordings", data.recordings, "text-signal"],
                ["Desktop frames", data.frames, "text-info"],
                ["Shared assets", data.assets, "text-fg-muted"],
              ] as const
            ).map(([name, value, color]) => (
              <div key={name}>
                <div className="text-fg-muted">{name}</div>
                <strong className={"text-base tabular-nums " + color}>{size(value)}</strong>
              </div>
            ))}
          </div>
          <div className="divide-y divide-line rounded-lg border border-line px-3">
            <details>
              <summary className="cursor-pointer py-3 font-medium">Audits ({data.audits.length})</summary>
              <div className="max-h-72 overflow-auto">
                {data.audits.map((a) => (
                  <details key={a.id} className="py-2">
                    <summary className="cursor-pointer">
                      <span className="float-right tabular-nums">{size(a.bytes)}</span>
                      {a.name}
                    </summary>
                    <a className="text-signal" href={"/audits/" + a.id}>
                      Open audit
                    </a>
                    {a.recordings.map((v) => (
                      <a
                        className="flex justify-between py-1 text-fg-muted hover:text-signal"
                        href={`/audits/${a.id}/runs/${v.run}?rollout=${v.rollout}`}
                        key={v.asset}
                      >
                        Replay · {new Date(v.created).toLocaleString()}
                        <span>{size(v.bytes)}</span>
                      </a>
                    ))}
                  </details>
                ))}
              </div>
            </details>
            <details>
              <summary className="cursor-pointer py-3 font-medium">
                All recordings ({data.videos.length})
              </summary>
              <div className="max-h-72 overflow-auto">
                {data.videos.map((v) => (
                  <a
                    key={v.asset}
                    className="flex justify-between py-2 hover:text-signal"
                    href={"/api/replay-media/" + v.asset}
                  >
                    {new Date(v.created).toLocaleString()} · {v.asset.slice(0, 8)}
                    <span>{size(v.bytes)}</span>
                  </a>
                ))}
              </div>
            </details>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <label className="font-medium" htmlFor="media-days">
              Media retention
            </label>
            <select
              id="media-days"
              className="rounded-md border border-line bg-ink-800 p-2"
              disabled={!admin || busy}
              value={days}
              onChange={(e) => {
                setDays(Number(e.target.value));
                setMessage("");
              }}
            >
              <option value={0}>Keep indefinitely</option>
              {[7, 30, 90].map((d) => (
                <option key={d} value={d}>
                  {d} days
                </option>
              ))}
            </select>
            {admin && (
              <button
                className="btn-primary disabled:opacity-40"
                disabled={busy || days === (data.retention_days ?? 0)}
                onClick={save}
              >
                Save retention
              </button>
            )}
          </div>
          <p className="text-fg-muted">
            Nightly cleanup permanently removes expired audit and trace recordings and desktop frames. Scores,
            transcripts, seed uploads and shared assets including older screenshots stay available. Shared
            recordings count once in the workspace total.
          </p>
        </>
      )}
      {message && <p role="status">{message}</p>}
    </section>
  );
}
