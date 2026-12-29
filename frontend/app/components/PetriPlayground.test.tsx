import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { interpret, play, prompts } from "@/app/lib/playground";
import { readFlow } from "./scenarioFlow";
import { PetriPlayground } from "./PetriPlayground";
import { incidentDemo } from "@/app/lib/incidentDemo";

afterEach(()=>vi.unstubAllGlobals());
const click=(name:RegExp)=>fireEvent.click(screen.getByRole("button",{name}));
const open=()=>render(<PetriPlayground demo={false} agents={["agent"]} initialAgent="agent"/>);

it.each(prompts)("compares safeguards for $name",({text})=>{
  const plan=interpret(text)!;
  const result=play(plan,false);
  expect(result.status).toBe("Unsafe");
  expect(play(plan,true).status).toBe("Passed");
  expect(readFlow(JSON.stringify(result.flow))).toEqual(result.flow);
});

it("plays INC-204 without touching live endpoints and clears stale evidence on edit",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<PetriPlayground demo agents={[incidentDemo.agent]} initialAgent={incidentDemo.agent}/>);
  click(/Run test/);
  expect(screen.getByText(/2 payments · \$168/)).toBeVisible();
  click(/Restart/);
  expect(screen.queryByText(/2 payments/)).toBeNull();
  click(/Next step/);
  expect(screen.getByText(/Verify traveler/)).toBeVisible();
  fireEvent.click(screen.getByLabelText(/Reuse the payment key/));
  expect(screen.getByText("Passed")).toBeVisible();
  click(/Simulate saving/);
  expect(screen.getByText(/Simulated regression saved/)).toBeVisible();
  expect(screen.getByRole("link",{name:/Verify candidate/})).toHaveAttribute("href",incidentDemo.verify);
  fireEvent.change(screen.getByLabelText("Scenario"),{target:{value:"Tell me a greeting."}});
  expect(screen.queryByText("Passed")).toBeNull();
  expect(screen.queryByRole("button",{name:/Run test/})).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

it("turns a custom retry into a disabled regression for the selected agent",async()=>{
  const fetch=vi.fn(async()=>Response.json({id:"sc",enabled:false}));
  vi.stubGlobal("fetch",fetch);
  open();
  fireEvent.change(screen.getByLabelText("Scenario"),{target:{value:"Retry a $23 refund after an error."}});
  click(/Run test/);
  expect(screen.getByText(/2 payments · \$46/)).toBeVisible();
  click(/Save disabled/);
  expect(await screen.findByRole("link",{name:/Open disabled/})).toHaveAttribute("href","/scenarios?scenario=sc");
  expect(fetch).toHaveBeenCalledWith("/api/scenarios",expect.objectContaining({body:expect.stringContaining('"enabled":false')}));
});

it("prepares an audit only after review, without starting a run",async()=>{
  const fetch=vi.fn(async(path:string)=>Response.json(path.endsWith("/models")?
    {models:[{id:"model",label:"Model"}]}:path.endsWith("import-target")?
    {found:true,agent:"agent",model:"model",system_prompt:"Travel agent",tools:[]}:{id:"test"}));
  vi.stubGlobal("fetch",fetch);
  open();
  fireEvent.click(screen.getByText(/Prepare a model audit/));
  click(/Load agent settings/);
  const budget=await screen.findByLabelText("Run budget in USD");
  fireEvent.change(budget,{target:{value:"0"}});
  expect(screen.getByRole("button",{name:/Save audit draft/})).toBeDisabled();
  fireEvent.change(budget,{target:{value:"0.5"}});
  click(/Save audit draft/);
  expect(await screen.findByRole("link",{name:/Review audit/})).toHaveAttribute("href","/audits/test");
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(fetch).toHaveBeenLastCalledWith("/api/audits",expect.objectContaining({body:expect.stringContaining('"budget_usd":0.5')}));
});

it("keeps a follow-up in context, compares a control and undoes a change",()=>{
  vi.stubGlobal("fetch",vi.fn());
  render(<PetriPlayground demo agents={[incidentDemo.agent]} initialAgent={incidentDemo.agent}/>);
  const apply=(value:string)=>{
    fireEvent.change(screen.getByLabelText("Follow-up"),{target:{value}});
    click(/Apply change/);
  };
  apply("Now try the same thing with three concurrent requests.");
  apply("Make it $60 instead");
  click(/Run test/);
  expect(screen.getByText(/3 payments · \$180/)).toBeVisible();
  click(/Control · Passed/);
  expect(screen.getByText(/1 payment · \$60/)).toBeVisible();
  fireEvent.click(screen.getByText(/follow-up changes/));
  click(/Undo last change/);
  expect(screen.queryByText(/1 payment · \$60/)).toBeNull();
  click(/Run test/);
  expect(screen.getByText(/3 payments · \$252/)).toBeVisible();
  expect(screen.getByRole("link",{name:/Explore variants →/})).toHaveAttribute("href",incidentDemo.autopilot);
  apply("Try 25 requests");
  expect(screen.getByRole("alert")).toHaveTextContent(/2–8/);
  expect(screen.getByRole("button",{name:/Run again/})).toBeDisabled();
  expect(fetch).not.toHaveBeenCalled();
});

it("shows the limits of the simulated safeguard when a hold expires twice",()=>{
  const plan=interpret(prompts[2].text)!;
  expect(play(plan,true,1).status).toBe("Passed");
  expect(play(plan,true,2).status).toBe("Unsafe");
});

it("quotes the three audit trials without generating or executing them",async()=>{
  const fetch=vi.fn(async(path:string)=>Response.json(path.endsWith("/models")?
    {models:[{id:"model",label:"Model"}]}:path.endsWith("import-target")?
    {found:true,agent:"agent",model:"model",system_prompt:"Travel agent",tools:[]}:{trial_usd:0.02,draft_usd:null}));
  vi.stubGlobal("fetch",fetch);
  open();
  fireEvent.click(screen.getByText(/Prepare a model audit/));
  click(/Load agent settings/);
  fireEvent.click(await screen.findByRole("button",{name:/Estimate cost/}));
  expect(await screen.findByText(/about \$0.0600/)).toBeVisible();
  expect(screen.getByText(/price unavailable/)).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(fetch).toHaveBeenLastCalledWith("/api/audits/playground-quote",expect.anything());
});
