"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import type { CostReport } from "@/app/lib/costs";
import { CostRecovery } from "./CostRecovery";

export function ModelPrices({ costs }: { costs: CostReport }) {
  const router = useRouter();
  const [prices, setPrices] = useState(costs.model_rates ?? {});
  const [model, setModel] = useState("");
  const [input, setInput] = useState("");
  const [output, setOutput] = useState("");
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);
  const missing = costs.models.filter(m => m.unpriced_calls > 0 && m.model && m.model !== "Unspecified model");
  const known = Object.hasOwn(prices, model.trim());
  function select(value: string) {
    setModel(value);
    const rate = prices[value.trim()];
    setInput(rate?.input?.toString() ?? "");
    setOutput(rate?.output?.toString() ?? "");
    setMessage("");
  }
  async function save(remove = false) {
    const name = model.trim();
    const rates = remove ? null : { input: Number(input), output: Number(output) };
    if (!name || (rates && Object.values(rates).some(r => !(r > 0 && r <= 100000)))) {
      setMessage("Enter a model ID and both USD rates above zero, up to 100,000.");
      return;
    }
    setSaving(true);
    setMessage("");
    try {
      const res = await fetch("/api/trends/costs/price", {
        method: "PUT",
        headers: { "Content-Type": "application/json", "X-Expected-Project": costs.project_id },
        body: JSON.stringify({ model: name, rates }),
      });
      if (!res.ok) {
        setMessage(res.status === 409 ? "Workspace changed. Reload before editing."
          : res.status === 403 ? "Only owners and admins can set rates."
          : res.status === 422 ? "Check the model ID and rates. A workspace can have up to 200 custom prices."
          : "Couldn’t update this price. Please retry.");
        return;
      }
      setPrices((await res.json()).model_rates);
      select("");
      setMessage(remove ? "Price removed for future calls." : "Price saved for future calls.");
      router.refresh();
    } catch {
      setMessage("Couldn’t save this price. Check your connection.");
    } finally {
      setSaving(false);
    }
  }
  return (
    <>
    <CostRecovery costs={costs} />
    <details className="px-5 pb-4 text-xs">
      <summary className="w-fit cursor-pointer text-signal">Custom model prices ({Object.keys(prices).length})</summary>
      <p className="my-3 leading-relaxed text-fg-muted">Use the exact model ID. Prices apply to new calls with token counts when neither the provider nor the catalog supplies a price. Saving a price leaves past totals unchanged.</p>
      <fieldset disabled={saving}>
        {Object.entries(prices).map(([name, rates]) => (
          <button key={name} type="button" onClick={() => select(name)}
            className="mb-2 mr-2 max-w-full truncate rounded-md border border-line px-2 py-1 hover:text-signal">
            {name} · ${rates.input} in / ${rates.output} out
          </button>
        ))}
        <form className="flex flex-wrap items-end gap-3" onSubmit={e => { e.preventDefault(); void save(); }}>
          <label className="min-w-0 flex-1 basis-48">Model ID
            <input value={model} autoComplete="off" list="missing-prices" maxLength={256}
              className="input mt-1 w-full" onChange={e => select(e.target.value)} />
          </label>
          <datalist id="missing-prices">{missing.map(m => <option key={m.model} value={m.model}>{m.unpriced_calls} unpriced</option>)}</datalist>
          <label>Input USD / 1M tokens
            <input className="input mt-1 block w-36" inputMode="decimal" value={input} onChange={e => setInput(e.target.value)} />
          </label>
          <label>Output USD / 1M tokens
            <input className="input mt-1 block w-36" inputMode="decimal" value={output} onChange={e => setOutput(e.target.value)} />
          </label>
          <button className="btn-primary">{known ? "Update price" : "Add price"}</button>
          {known && <button type="button" className="btn-ghost text-fail" onClick={() => save(true)}>Remove price</button>}
        </form>
      </fieldset>
      {message && <p role="status" className="mt-2 text-fg-muted">{message}</p>}
    </details>
    </>
  );
}
