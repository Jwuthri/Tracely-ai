"use client";

import { useEffect, useRef, useState } from "react";

type Props = {
  step: "type" | "library" | "config" | "schema";
  aiOpen: boolean;
  hasName: boolean;
  kind: "structural" | "code" | "decision" | "prompt";
  problem: string;
  needsSchema: boolean;
  onExit: () => void;
};

type Tip = { target: string; title: string; hint: string; blocked?: boolean };

function tips({ step, aiOpen, hasName, kind, problem, needsSchema }: Props): Tip[] {
  if (step === "type") return aiOpen
    ? [{ target: "ai", title: "Describe your check", hint: "Say what to grade and what counts as a pass. Choose Generate to review a draft." }]
    : [{ target: "manual", title: "Start with Manual", hint: "Choose Manual to build a check yourself. You can also pick a template or use AI and continue the guide." }];
  if (step === "library") return [
    { target: "templates", title: "Choose a template", hint: "Pick an available check to customize. If all are installed, go back and choose Manual." },
  ];
  if (step === "schema") return [
    { target: "schema", title: "Define the output", hint: "Add at least one field and choose its data type." },
    { target: "save", title: "Save your evaluator", hint: "Choose Create Column when ready. You can find the results in Traces." },
  ];
  return [
    { target: "level", title: "Choose what to grade", hint: "Conversation grades a whole thread. Message grades one turn. Step grades individual operations." },
    { target: "name", title: "Name the column", hint: "Use a short name you’ll recognize in Traces, like “Refund accuracy”.", blocked: !hasName },
    { target: kind, title: "Define the check", blocked: !!problem,
      hint: kind === "structural" ? "Review the built-in check’s parameters. Keep the defaults or adjust them for your agent."
        : kind === "code" ? "Write evaluate(item) and return True or False. Test it on recent traces before you save."
        : kind === "decision" ? "Ask one question, describe each possible answer and choose which answers pass."
        : "Tell the judge what to look for and how to score it. For example, give full credit only when the refund matches the policy." },
    { target: "save", title: needsSchema ? "Continue to the schema" : "Review and create",
      hint: needsSchema ? "Select Next to define the fields the judge should return."
        : "Check whether to run on new traces. Choose Create Column when ready, then open Traces to see scores." },
  ];
}

// The wizard owns page changes and validation. The guide only moves the highlight.
export function ColumnWalkthrough(props: Props) {
  const [index, setIndex] = useState(0);
  const panel = useRef<HTMLDivElement>(null);
  const steps = tips(props);
  const tip = steps[index];
  useEffect(() => {
    const dialog = panel.current?.closest('[role="dialog"]');
    const field = dialog?.querySelector<HTMLElement>(`[data-column-guide="${tip.target}"]`);
    if (!field) return;
    const classes = ["ring-2", "ring-signal", "ring-offset-4", "ring-offset-ink-900", "rounded-lg"];
    const added = classes.filter(name => !field.classList.contains(name));
    field.classList.add(...added);
    // The save button sticks to the viewport. Reveal the automatic grading option above it.
    if (tip.target === "save") {
      const body = panel.current?.nextElementSibling;
      if (body) body.scrollTop = body.scrollHeight;
    } else {
      field.scrollIntoView?.({ block: "start", inline: "nearest" });
    }
    return () => field.classList.remove(...added);
  }, [tip.target]);

  return (
    <div ref={panel} role="region" aria-label="Column walkthrough" className="border-b border-signal/25 bg-signal/5 px-5 py-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-signal">Guided setup{steps.length > 1 && ` · ${index + 1} of ${steps.length}`}</span>
        <button type="button" className="text-xs text-fg-muted hover:text-fg" onClick={props.onExit}>Exit guide</button>
      </div>
      <div aria-live="polite" className="mt-1 text-[13px] leading-relaxed text-fg-muted">
        <strong className="text-fg">{tip.title}. </strong>{tip.hint}
        {tip.target === props.kind && props.problem && <p className="text-warn">{props.problem}</p>}
      </div>
      {steps.length > 1 && (
        <div className="mt-2 flex items-center gap-2">
          <div className="mr-auto flex gap-1" aria-hidden>
            {steps.map((s, i) => <span key={s.target} className={`h-1 w-5 rounded-full ${i <= index ? "bg-signal" : "bg-line"}`} />)}
          </div>
          {index > 0 && <button type="button" className="btn-ghost" onClick={() => setIndex(index - 1)}>Previous</button>}
          {index < steps.length - 1 && (
            <button type="button" className="btn-primary" disabled={tip.blocked} onClick={() => setIndex(index + 1)}>Next</button>
          )}
        </div>
      )}
    </div>
  );
}
