// Workspace UI defaults (`projects.ui_prefs`): one dict, several owners — the trace table's
// hidden span types, the assistant's voice. The backend PUT replaces the WHOLE dict, so a write
// must start from what the server holds now, never from a snapshot taken when a component
// mounted (another teammate may have saved since) and never from nothing (a failed read).

type Fetch = typeof fetch;

/** `current` with `key` set to `value`; every other key kept. */
export function withPref(
  current: Record<string, unknown>,
  key: string,
  value: unknown,
): Record<string, unknown> {
  return { ...current, [key]: value };
}

/** Set one workspace pref, keeping the rest. Reads the current dict first and writes nothing
 * when that read fails: a PUT from an empty base would wipe every other key for the whole team.
 * Resolves to whether the pref was saved. */
export async function saveUiPref(key: string, value: unknown, fetchImpl: Fetch = fetch): Promise<boolean> {
  try {
    const r = await fetchImpl("/api/project/ui-prefs", { cache: "no-store" });
    if (!r.ok) return false;
    const d = (await r.json()) as { prefs?: unknown };
    const prefs = d?.prefs;
    if (!prefs || typeof prefs !== "object" || Array.isArray(prefs)) return false;
    const w = await fetchImpl("/api/project/ui-prefs", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prefs: withPref(prefs as Record<string, unknown>, key, value) }),
    });
    return w.ok;
  } catch {
    return false;
  }
}
