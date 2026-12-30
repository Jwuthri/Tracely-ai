import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { interpret, play, prompts } from "@/app/lib/playground";
import { readFlow } from "./scenarioFlow";
import { PetriPlayground } from "./PetriPlayground";
import { incidentDemo } from "@/app/lib/incidentDemo";

afterEach(()=>vi.unstubAllGlobals());
const click=(name:RegExp)=>fireEvent.click(screen.getByRole("button",{name}));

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
  render(<PetriPlayground/>);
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

it("keeps a follow-up in context, compares a control and undoes a change",()=>{
  vi.stubGlobal("fetch",vi.fn());
  render(<PetriPlayground/>);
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
