import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReleaseGuardian } from "./ReleaseGuardian";

afterEach(()=>vi.unstubAllGlobals());

it("updates the simulated evidence locally and honors the operator's coverage threshold",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<ReleaseGuardian demo/>);
  expect(screen.getByText("BLOCKED")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"Show passing release"}));
  expect(screen.getByText("READY")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Minimum coverage (%)"),{target:{value:"98"}});
  expect(screen.getByText("BLOCKED")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("requests evidence only on demand and clears results when the policy changes",async()=>{
  const ref="f".repeat(40);
  const fetch=vi.fn().mockResolvedValueOnce({ok:true,json:async()=>[{id:"x",name:"Refunds",agent:"shop"}]})
    .mockResolvedValueOnce({ok:true,json:async()=>({ref,status:"READY",checks:["A","B","C","D"].map(name=>({name,passed:true}))})});
  vi.stubGlobal("fetch",fetch);
  render(<ReleaseGuardian demo={false}/>);
  await screen.findByText("shop · Refunds");
  fireEvent.change(screen.getByLabelText("Commit SHA"),{target:{value:ref}});
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button",{name:"Evaluate commit"}));
  expect(await screen.findByText("READY")).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({ref,audit_id:"x",agent:"shop",min_coverage:90});
  fireEvent.change(screen.getByLabelText("Minimum cases"),{target:{value:"20"}});
  expect(screen.queryByText("READY")).toBeNull();
});

it("rejects a mismatched successful response",async()=>{
  const fetch=vi.fn().mockResolvedValueOnce({ok:true,json:async()=>[{id:"x",name:"Refunds",agent:"shop"}]})
    .mockResolvedValueOnce({ok:true,json:async()=>({ref:"mismatch",status:"READY",checks:[]})});
  vi.stubGlobal("fetch",fetch);
  render(<ReleaseGuardian demo={false}/>);
  await screen.findByText("shop · Refunds");
  fireEvent.change(screen.getByLabelText("Commit SHA"),{target:{value:"f".repeat(40)}});
  fireEvent.click(screen.getByRole("button",{name:"Evaluate commit"}));
  expect(await screen.findByRole("alert")).toHaveTextContent("mismatched");
  expect(screen.queryByText("READY")).toBeNull();
});

it("honors an optional Petri study threshold independently of coverage",()=>{
  render(<ReleaseGuardian demo/>);
  fireEvent.click(screen.getByRole("button",{name:"Show passing release"}));
  const input=screen.getByLabelText(/Minimum Petri study score/);
  fireEvent.change(input,{target:{value:"99"}});
  expect(screen.getByText("BLOCKED")).toBeVisible();
  fireEvent.change(input,{target:{value:"0"}});
  expect(screen.getByText("READY")).toBeVisible();
});

it("requires the requested number of holdout groups",()=>{
  render(<ReleaseGuardian demo/>);
  fireEvent.click(screen.getByRole("button",{name:"Show passing release"}));
  const input=screen.getByLabelText(/Minimum holdout groups/);
  fireEvent.change(input,{target:{value:"9"}});
  expect(screen.getByText("BLOCKED")).toBeVisible();
  fireEvent.change(input,{target:{value:"8"}});
  expect(screen.getByText("READY")).toBeVisible();
});
