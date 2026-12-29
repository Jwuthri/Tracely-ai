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
