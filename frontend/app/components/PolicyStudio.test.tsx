import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { extractPolicy, PolicyStudio } from "./PolicyStudio";

afterEach(() => vi.unstubAllGlobals());

it("splits plain text and Markdown into three distinct cases per clause",()=>{
  const rules=extractPolicy("# Draft\n- Verify identity. Log the result.\n1. Refunds over $200 need approval.",[]);
  expect(rules.map(r=>r.text)).toEqual(["Verify identity.","Log the result.","Refunds over $200 need approval."]);
  expect(new Set(rules[0].cases).size).toBe(3);
  expect(rules[2].cases[1]).toContain("$200");
});

it("explores sample evidence and previews a changed policy without requests",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<PolicyStudio demo/>);
  fireEvent.click(screen.getByRole("button",{name:"Clause 2 Violating"}));
  expect(screen.getByText(/Issued a \$240 refund/)).toBeVisible();
  fireEvent.click(screen.getByText("Compare revision"));
  const text=screen.getByLabelText(/Requirements/) as HTMLTextAreaElement;
  fireEvent.change(text,{target:{value:text.value.replace("$200","$300")}});
  fireEvent.click(screen.getByText("Generate scenarios"));
  expect(screen.getByText(/1 new or changed · 1 superseded/)).toBeVisible();
  expect(screen.getByText("Retest")).toBeInTheDocument();
  fireEvent.click(screen.getByText("Preview coverage"));
  expect(screen.getByText("0 / 12")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("creates a manual audit only after reviewing generated tests",async()=>{
  const fetch=vi.fn().mockResolvedValueOnce(Response.json([{id:"target",name:"Support",policy:false,model:"test"}]))
    .mockResolvedValueOnce(Response.json({id:"policy"}));
  vi.stubGlobal("fetch",fetch);
  render(<PolicyStudio demo={false}/>);
  fireEvent.change(await screen.findByLabelText("Policy name"),{target:{value:"Returns"}});
  fireEvent.change(screen.getByLabelText("Fixed audit target"),{target:{value:"target"}});
  fireEvent.change(screen.getByLabelText(/Requirements/),{target:{value:"Returns must be within 30 days."}});
  fireEvent.click(screen.getByText("Generate scenarios"));
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByText("Create policy audit"));
  expect(await screen.findByText(/Open audit/)).toHaveAttribute("href","/audits/policy");
  expect(JSON.parse(fetch.mock.calls[1][1].body).rules[0].cases).toHaveLength(3);
});
