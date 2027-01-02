import Link from "next/link";

/** Opens a model call from a trace in the prompt playground, with its messages filled in. */
export function PlaygroundLink({ trace, span, className }: { trace: string; span: string; className?: string }) {
  return (
    <Link className={className} href={"/prompts/playground?" + new URLSearchParams({ trace, span })}>
      Open in playground
    </Link>
  );
}
