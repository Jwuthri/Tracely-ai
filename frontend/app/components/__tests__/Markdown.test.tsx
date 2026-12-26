import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { Markdown } from "../Markdown";

const html = (md: string) => renderToStaticMarkup(<Markdown content={md} />);

describe("Markdown tables", () => {
  it("accepts optional outer pipes and preserves escaped pipes", () => {
    const out = html("Plan | Rate\n:---|---:\nA \\| B | $25");
    expect(out).toContain("<table");
    expect(out).toContain("A | B");
    expect(out.match(/<td /g)).toHaveLength(2);
    expect(html("| literal |")).not.toContain("<table");
  });

  it("leaves unsafe links inert and escapes HTML in trace text", () => {
    const out = html("[bad](javascript:bad) <script>alert(0)</script>");
    expect(out).not.toContain("href=");
    expect(out).not.toContain("<script>");
  });

  it("renders a pipe table as a table, header and links included", () => {
    const out = html("Your audits:\n| Audit | Rate |\n|---|---|\n| [Form check](/audits/1) | **0%** |\n| Other | none |\n\nDone.");
    expect(out).toContain("<th");
    expect(out.match(/<tr>/g)).toHaveLength(3);
    expect(out).toContain('href="/audits/1"');
    expect(out).toContain("<strong");
    expect(out).not.toContain("---");
    expect(out).toContain("Your audits:");
    expect(out).toContain("Done.");
  });

  it("does not hang on a stray pipe line", () => {
    expect(html("| not a table")).toContain("not a table");
  });
});
