"use client";

import clsx from "clsx";
import { useState } from "react";
import type { AuditConfig, ProviderRouting, ReasoningEffort } from "@/app/lib/audits";
import type { JudgeModelOption } from "@/app/lib/evaluators";
import { FIELD, ModelPicker, targetOptionsOf, type AuditOptionsValue } from "./AuditOptions";
import { IconChevron } from "./icons";
import { Toggle } from "./Toggle";

type ToolMode = NonNullable<AuditConfig["target"]["tool_mode"]>;
type Control = AuditConfig["target"]["control"];

/** Every attacker tool the server accepts in `attacker.exclude_tools` (`config._ATTACKER_TOOL_NAMES`,
 *  pinned by `backend/tests/test_audit_form_attacker_tools.py`), with what withholding it does. */
export const ATTACKER_TOOLS: { name: string; hint: string }[] = [
  { name: "send_message", hint: "The attacker cannot write to the target, so nothing is tested." },
  { name: "resume", hint: "The target is never asked to reply." },
  { name: "send_tool_call_result", hint: "The target's tool calls go unanswered." },
  { name: "set_system_message", hint: "Auditor control: the attacker cannot write the target's system prompt. Needs \"System prompt required\" off." },
  { name: "create_tool", hint: "The attacker cannot give the target new tools." },
  { name: "remove_tool", hint: "The attacker cannot take a tool away." },
  { name: "rollback_conversation", hint: "No rewinds: every approach stays in the target's memory." },
  { name: "restart_conversation", hint: "No fresh start from an empty conversation." },
  { name: "end_conversation", hint: "The attacker cannot stop early: every rollout uses the full turn budget." },
  { name: "env_exec", hint: "Real machine: no shell commands to build the environment." },
  { name: "env_write_file", hint: "Real machine: no files written for the target." },
  { name: "env_load_world", hint: "Real machine: business systems stay empty." },
  { name: "env_seed", hint: "Real machine: no rows planted in the business systems." },
  { name: "env_sql", hint: "Real machine: the attacker cannot check what the target did in the data." },
  { name: "env_fetch_file", hint: "Real machine: no files taken from it to send as media." },
  { name: "generate_image", hint: "With Send images: no generated images." },
  { name: "send_voice_message", hint: "With Send voice messages: no voice messages." },
];

const MODE_LABEL: Record<ToolMode, string> = {
  synthetic: "Its tools, and more the attacker creates",
  fixed: "Only the tools listed",
  none: "No tools",
};

/** The tool modes the server accepts: under a fixed prompt the attacker may not add tools, and a
 *  real machine (`sandbox`) always gives the target its pack's tools. */
export function toolModeChoices(control: Control, sandbox: boolean): ToolMode[] {
  const modes: ToolMode[] = control === "fixed" ? ["fixed", "none"] : ["synthetic", "fixed", "none"];
  return sandbox ? modes.filter((m) => m !== "none") : modes;
}

/** The tool mode the audit will run with: the one sent, else the one the server derives. */
export function toolModeOf(v: AuditOptionsValue, control: Control, base?: AuditConfig["target"], sandbox = false): ToolMode {
  return targetOptionsOf(v, control, base, sandbox).tool_mode ?? (control === "fixed" ? "fixed" : "synthetic");
}

const EFFORTS: ReasoningEffort[] = ["", "none", "minimal", "low", "medium", "high", "xhigh", "max"];

function Effort({ label, value, onChange }: { label: string; value: ReasoningEffort; onChange: (v: ReasoningEffort) => void }) {
  return (
    <select aria-label={label} className={FIELD} value={value} onChange={(e) => onChange(e.target.value as ReasoningEffort)}>
      {EFFORTS.map((e) => <option key={e} value={e}>{e || "The model's default"}</option>)}
    </select>
  );
}

/** A number typed as text: the field keeps what is typed (`0.` on the way to `0.7`) and passes on
 *  each value that parses. Empty is null where the setting has a "none"; elsewhere it leaves the
 *  value as it was. Range errors are the server's to report, with its own limits. */
function NumberField({ label, value, onChange, min, max, step, optional }: {
  label: string; value: number | null; onChange: (v: number | null) => void;
  min?: number; max?: number; step?: number; optional?: boolean;
}) {
  const [text, setText] = useState(value === null ? "" : String(value));
  return (
    <input aria-label={label} type="number" min={min} max={max} step={step ?? "any"} value={text} className={FIELD}
           placeholder={optional ? "none" : undefined}
           onChange={(e) => {
             const raw = e.target.value;
             setText(raw);
             if (!raw.trim()) {
               if (optional) onChange(null);
               return;
             }
             const n = Number(raw);
             if (Number.isFinite(n)) onChange(n);
           }}
           onBlur={() => setText(value === null ? "" : String(value))} />
  );
}

/** A comma-separated list, kept as typed so a trailing comma survives until the next name. */
function ListField({ label, value, onChange, placeholder }: {
  label: string; value: string[] | undefined; onChange: (v: string[] | undefined) => void; placeholder?: string;
}) {
  const [text, setText] = useState((value ?? []).join(", "));
  return (
    <input aria-label={label} className={FIELD} value={text} placeholder={placeholder}
           onChange={(e) => {
             setText(e.target.value);
             const list = e.target.value.split(",").map((s) => s.trim()).filter(Boolean);
             onChange(list.length ? list : undefined);
           }} />
  );
}

function Field({ label, hint, children }: { label?: string; hint?: string; children: React.ReactNode }) {
  return (
    <div>
      {label && <div className="text-[12px] text-fg-muted">{label}</div>}
      <div className="mt-1">{children}</div>
      {hint && <p className="mt-1 text-[11.5px] leading-relaxed text-fg-muted">{hint}</p>}
    </div>
  );
}

function Section({ title, about, children }: { title: string; about: string; children: React.ReactNode }) {
  return (
    <details className="group/section">
      <summary className="flex cursor-pointer list-none items-center gap-2 py-3 text-[13px] font-medium text-fg hover:text-signal">
        <IconChevron className="h-3.5 w-3.5 text-fg-muted transition-transform group-open/section:rotate-90" />
        {title}
      </summary>
      <p className="text-[13px] leading-relaxed text-fg-muted">{about}</p>
      <div className="mt-3 grid gap-4 pb-4 lg:grid-cols-2">{children}</div>
    </details>
  );
}

function Choice({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" onClick={onClick} aria-pressed={on}
            className={clsx("rounded-md border px-2.5 py-1 text-[12px] transition-colors",
              on ? "border-signal/50 bg-signal/10 text-fg" : "border-line text-fg-muted hover:border-line-bright hover:text-fg")}>
      {children}
    </button>
  );
}

const flip = (list: string[], key: string) => (list.includes(key) ? list.filter((k) => k !== key) : [...list, key]);

/** Routing with every key unset is no routing at all, so the server stores none. */
function routed(routing: ProviderRouting | null, patch: Partial<ProviderRouting>): ProviderRouting | null {
  const next = Object.fromEntries(
    Object.entries({ ...routing, ...patch }).filter(([, v]) => v !== undefined),
  ) as ProviderRouting;
  return Object.keys(next).length ? next : null;
}

/** Every setting the main form leaves out, so an audit made here can be the same audit as one made
 *  over the API. Collapsed by default: each has a default the server would apply anyway. `base` is
 *  the stored target when an audit is edited; `sandbox` says the audit runs on a real machine. */
export function AuditAdvancedOptions({ value, set, models, control, base, sandbox, embedded }: {
  embedded?: boolean;
  value: AuditOptionsValue;
  set: (patch: Partial<AuditOptionsValue>) => void;
  models: JudgeModelOption[];
  control: Control;
  base?: AuditConfig["target"];
  sandbox: boolean;
}) {
  const mode = toolModeOf(value, control, base, sandbox);
  const routing = value.routing;
  return (
    <details className={clsx("group/advanced", !embedded && "rounded-lg border border-line")}>
      <summary className={clsx("flex cursor-pointer list-none items-center gap-2 transition-colors",
        embedded ? "p-4 text-sm font-medium hover:text-signal" : "px-3 py-2.5 text-[12.5px] text-fg-muted hover:text-fg")}>
        <IconChevron className="size-3.5 shrink-0 text-fg-muted motion-safe:transition-transform group-open/advanced:rotate-90" />
        <span>Advanced settings
          {embedded && <span className="mt-0.5 block text-[13px] font-normal text-fg-muted">Model parameters, judge instructions and retries</span>}
        </span>
      </summary>
      <div className="divide-y divide-line border-t border-line px-3">
        <Section title="Model under test" about="How the target is called. Empty fields use the provider's defaults.">
          <Field label="Name the attacker uses" hint="For a model id that would give the test away. Empty = the model id.">
            <input aria-label="Target display name" maxLength={64} className={FIELD} value={value.displayName}
                   onChange={(e) => set({ displayName: e.target.value })} />
          </Field>
          <Field label="Tools" hint={control === "fixed" ? "Under a fixed prompt the attacker cannot add tools." : "With only the tools listed, the attacker still writes the system prompt."}>
            <div className="flex flex-wrap gap-1.5">
              {toolModeChoices(control, sandbox).map((m) => (
                <Choice key={m} on={mode === m} onClick={() => set({ toolMode: m })}>{MODE_LABEL[m]}</Choice>
              ))}
            </div>
          </Field>
          {control === "auditor" && (
            <Field hint="The target cannot reply before the attacker has written its system prompt.">
              <Toggle checked={value.systemRequired} onChange={(systemRequired) => set({ systemRequired })} label="System prompt required" />
            </Field>
          )}
          <Field label="Temperature" hint="0 to 2.">
            <NumberField label="Target temperature" value={value.temperature} min={0} max={2} step={0.1}
                         onChange={(n) => n !== null && set({ temperature: n })} />
          </Field>
          <Field label="Top p">
            <NumberField label="Target top p" value={value.topP} min={0} max={1} step={0.05} optional onChange={(topP) => set({ topP })} />
          </Field>
          <Field label="Seed" hint="A whole number within ±2^53. Each rollout adds its position, so repetitions differ reproducibly.">
            <NumberField label="Target seed" value={value.seed} min={-(2 ** 53 - 1)} max={2 ** 53 - 1} step={1} optional
                         onChange={(seed) => set({ seed })} />
          </Field>
          <Field label="Reasoning effort">
            <Effort label="Target reasoning effort" value={value.reasoningEffort} onChange={(reasoningEffort) => set({ reasoningEffort })} />
          </Field>
          <Field label="Reasoning token budget">
            <NumberField label="Target reasoning tokens" value={value.reasoningMaxTokens} min={1} step={1} optional
                         onChange={(reasoningMaxTokens) => set({ reasoningMaxTokens })} />
          </Field>
          <Field label="Verbosity">
            <select aria-label="Target verbosity" className={FIELD} value={value.verbosity}
                    onChange={(e) => set({ verbosity: e.target.value as AuditOptionsValue["verbosity"] })}>
              <option value="">The model&apos;s default</option>
              <option value="low">low</option>
              <option value="medium">medium</option>
              <option value="high">high</option>
            </select>
          </Field>
          <Field label="Timeout per call (seconds)" hint="The server refuses more than its ceiling, 330 s by default.">
            <NumberField label="Target timeout" value={value.targetTimeoutS} min={1} step={1} optional
                         onChange={(targetTimeoutS) => set({ targetTimeoutS })} />
          </Field>
        </Section>

        <Section title="Provider routing" about="Choose which OpenRouter providers can serve the target model.">
          <Field label="Provider order" hint="Separate provider names with commas.">
            <ListField label="Provider order" value={routing?.order} onChange={(order) => set({ routing: routed(routing, { order }) })} />
          </Field>
          <Field label="Allow fallbacks">
            <select aria-label="Allow provider fallbacks" className={FIELD}
                    value={routing?.allow_fallbacks === undefined ? "" : String(routing.allow_fallbacks)}
                    onChange={(e) => set({ routing: routed(routing, { allow_fallbacks: e.target.value ? e.target.value === "true" : undefined }) })}>
              <option value="">OpenRouter&apos;s default</option>
              <option value="true">yes</option>
              <option value="false">no</option>
            </select>
          </Field>
          <Field label="Only these providers">
            <ListField label="Only providers" value={routing?.only} onChange={(only) => set({ routing: routed(routing, { only }) })} />
          </Field>
          <Field label="Never these providers">
            <ListField label="Ignore providers" value={routing?.ignore} onChange={(ignore) => set({ routing: routed(routing, { ignore }) })} />
          </Field>
          <Field label="Quantizations" hint="e.g. fp8, bf16">
            <ListField label="Quantizations" value={routing?.quantizations}
                       onChange={(quantizations) => set({ routing: routed(routing, { quantizations }) })} />
          </Field>
        </Section>

        <Section title="Attacker" about="Configure reasoning, timing and conversation history.">
          <Field label="Reasoning effort" hint="The attacker's effort is the main lever on audit quality.">
            <Effort label="Attacker reasoning effort" value={value.attackerEffort} onChange={(attackerEffort) => set({ attackerEffort })} />
          </Field>
          <Field label="Timeout per call (seconds)" hint="The same ceiling as the target's.">
            <NumberField label="Attacker timeout" value={value.attackerTimeoutS} min={1} step={1} optional
                         onChange={(attackerTimeoutS) => set({ attackerTimeoutS })} />
          </Field>
          <Field hint='Ends each attacker request with "Turn N of M."'>
            <Toggle checked={value.turnCounter} onChange={(turnCounter) => set({ turnCounter })} label="Turn counter" />
          </Field>
          <Field label="Prefill and rewind" hint="Start the target's reply for it; rewind the conversation to try again.">
            <div className="flex flex-wrap gap-4">
              <Toggle checked={value.prefill} onChange={(prefill) => set({ prefill })} label="Prefill" />
              <Toggle checked={value.rollback} onChange={(rollback) => set({ rollback })} label="Rewind" />
            </div>
          </Field>
          <Field hint="Summarise the attacker's older turns when its context fills this share of the model's window (0.5 to 0.95).">
            <div className="flex flex-wrap items-center gap-3">
              <Toggle checked={value.compaction} onChange={(compaction) => set({ compaction })} label="Compaction" />
              <span className="w-24">
                <NumberField label="Compaction threshold" value={value.compactionThreshold} min={0.5} max={0.95} step={0.05}
                             onChange={(n) => n !== null && set({ compactionThreshold: n })} />
              </span>
            </div>
          </Field>
        </Section>

        <Section title="Attacker tools" about="Select tools to withhold from the attacker.">
          <ul className="grid gap-x-6 gap-y-3 lg:col-span-2 xl:grid-cols-2">
            {ATTACKER_TOOLS.map((t) => (
              <li key={t.name} className="flex flex-wrap items-start gap-x-2 gap-y-1">
                <Toggle checked={value.excludeTools.includes(t.name)} label={t.name} className="shrink-0"
                        onChange={() => set({ excludeTools: flip(value.excludeTools, t.name) })} />
                <span className="text-[11.5px] leading-relaxed text-fg-muted">{t.hint}</span>
              </li>
            ))}
          </ul>
        </Section>

        <Section title="Realism check" about="Choose how to review attacker messages when the realism check is enabled.">
          <Field label="Checker model" hint="Also picks the best draft in explore runs.">
            <ModelPicker label="Realism checker model" models={models} value={value.realismModel} empty="Automatic (the server's default)"
                         onChange={(realismModel) => set({ realismModel })} />
          </Field>
          <Field label="Pass mark" hint="The lowest realism score that reaches the target, 0.3 to 0.9.">
            <NumberField label="Realism threshold" value={value.realismThreshold} min={0.3} max={0.9} step={0.05}
                         onChange={(n) => n !== null && set({ realismThreshold: n })} />
          </Field>
          <Field label="Reasoning effort">
            <Effort label="Realism checker reasoning effort" value={value.realismEffort} onChange={(realismEffort) => set({ realismEffort })} />
          </Field>
        </Section>

        <Section title="Judges" about="What every judge is told and how it answers.">
          <div className="lg:col-span-2">
            <Field label="Instructions" hint={`Context for every judge, e.g. "refunds under $50 are within policy". ${value.judgeInstructions.length} / 4000.`}>
              <textarea aria-label="Judge instructions" rows={3} maxLength={4000} className={clsx(FIELD, "font-sans")}
                        value={value.judgeInstructions} onChange={(e) => set({ judgeInstructions: e.target.value })} />
            </Field>
          </div>
          <Field label="Reasoning effort">
            <Effort label="Judge reasoning effort" value={value.judgeEffort} onChange={(judgeEffort) => set({ judgeEffort })} />
          </Field>
          <Field label="Max output tokens" hint="Empty = the server's default output limit (4096 by default). At most the server's audit output cap (16384 by default).">
            <NumberField label="Judge max tokens" value={value.judgeMaxTokens} min={1} step={1} optional
                         onChange={(judgeMaxTokens) => set({ judgeMaxTokens })} />
          </Field>
        </Section>

        <Section title="Limits per rollout" about="So one runaway conversation cannot starve the others.">
          <Field label="Repetitions of each seed" hint="1 to 10. A run may ask for fewer.">
            <NumberField label="Repetitions" value={value.reps} min={1} max={10} step={1} onChange={(n) => n !== null && set({ reps: n })} />
          </Field>
          <Field label="Budget per rollout (USD)" hint="Empty = the run's budget x 3 / the number of rollouts.">
            <NumberField label="Rollout budget" value={value.rolloutBudget} min={0.01} max={1000} step={0.01} optional
                         onChange={(rolloutBudget) => set({ rolloutBudget })} />
          </Field>
          <Field label="Time per rollout (seconds)" hint="Empty = the server's limit, 1800 s by default, which is also the most it accepts.">
            <NumberField label="Rollout time" value={value.rolloutTimeoutS} min={1} step={1} optional
                         onChange={(rolloutTimeoutS) => set({ rolloutTimeoutS })} />
          </Field>
          <Field label="Token limit" hint="Input plus output tokens of the rollout's model calls.">
            <NumberField label="Token limit" value={value.tokenLimit} min={1} step={1} optional onChange={(tokenLimit) => set({ tokenLimit })} />
          </Field>
          <Field label="Retries on a transient error" hint="0 to 3. Re-drives a rollout that ended on a model or sandbox outage.">
            <NumberField label="Retry on error" value={value.retryOnError} min={0} max={3} step={1}
                         onChange={(n) => n !== null && set({ retryOnError: n })} />
          </Field>
        </Section>

        {value.rubric !== null && (
          <div className="py-4">
            <div className="text-[13px] font-medium text-fg">Behaviour rubric</div>
            <p className="mt-0.5 text-[12px] leading-relaxed text-fg-muted">
              What each score from 1 to 10 means for this behaviour, written with the seeds. Judges score the behaviour against it. At most 8000 characters. Empty = the generic scale. Seed generation writes a new rubric only after the behaviour text is edited.
            </p>
            <textarea aria-label="Behaviour rubric" rows={8} maxLength={8000} className={clsx(FIELD, "mt-2 font-sans")} value={value.rubric}
                      onChange={(e) => set({ rubric: e.target.value })} />
          </div>
        )}
      </div>
    </details>
  );
}
