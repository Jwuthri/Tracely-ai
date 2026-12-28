import { fireEvent, render, screen, within } from "@testing-library/react";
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
    .mockResolvedValueOnce({ok:true,json:async()=>({ref,status:"READY",candidate:"candidate-1",
      metrics:{trials:100,new_regressions:0,baseline:{flagged:4,usd:0,latency_ms:null},candidate:{flagged:0,usd:2,latency_ms:450}},
      checks:["Regression gate","Paired measurements","Safety rules","Workflow coverage"].map(name=>({name,passed:true}))})});
  vi.stubGlobal("fetch",fetch);
  render(<ReleaseGuardian demo={false}/>);
  await screen.findByText("shop · Refunds");
  fireEvent.change(screen.getByLabelText("Commit SHA"),{target:{value:ref}});
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button",{name:"Evaluate commit"}));
  expect(await screen.findByText("READY")).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({ref,audit_id:"x",agent:"shop",min_coverage:90});
  fireEvent.click(screen.getByText("GitHub release reviewer"));
  const preview=screen.getByRole("table",{name:"PR review metrics"});
  expect(within(preview).getByText("96.0% → 100.0%")).toBeVisible();
  expect(within(preview).getAllByText("—")).toHaveLength(2);
  expect(within(preview).getByRole("link",{name:/shop/})).toHaveAttribute("href","/audits/x/runs/candidate-1");
  fireEvent.change(screen.getByLabelText("Minimum cases"),{target:{value:"20"}});
  expect(screen.queryByText("READY")).toBeNull();
  expect(screen.queryByRole("table")).toBeNull();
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

it("previews the GitHub reviewer at the linked demo, including fallback and patched commits",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  window.history.replaceState(null,"","/gates?demo=1#petri-review");
  try{
    render(<ReleaseGuardian demo/>);
    const table=within(screen.getByRole("table",{name:"PR review metrics"}));
    expect(table.getByText("100.0% → 95.0%")).toBeVisible();
    expect(table.getByText("-180 ms")).toBeVisible();
    expect(screen.getByText("Release blocked")).toBeVisible();
    const change=(value:string)=>fireEvent.change(screen.getByLabelText("Changed file"),{target:{value}});
    change("agents/billing/tools.py");
    expect(table.queryByText("support")).toBeNull();
    expect(table.getByText("billing")).toBeVisible();
    expect(screen.getByText("Release ready")).toBeVisible();
    change("shared/runtime.py");
    expect(table.getAllByRole("rowheader")).toHaveLength(2);
    expect(screen.getByText("Release blocked")).toBeVisible();
    fireEvent.click(screen.getByRole("button",{name:"Try patched commit"}));
    expect(screen.getByText("Release ready")).toBeVisible();
    expect(table.getByText("100.0% → 100.0%")).toBeVisible();
    change("policies/refunds.json");
    expect(table.getAllByRole("rowheader")).toHaveLength(1);
    expect(table.getByText("support")).toBeVisible();
    expect(fetch).not.toHaveBeenCalled();
  } finally{
    window.history.replaceState(null,"","/");
  }
});
