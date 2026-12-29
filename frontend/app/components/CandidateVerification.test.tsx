import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CandidateVerification } from "./CandidateVerification";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { fixture } from "@/app/lib/verifyAgents";
import { simulate } from "./scenarioFlow";

afterEach(()=>vi.unstubAllGlobals());

it("replays the shared incident locally and shows the effect of keyed refunds",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<CandidateVerification demo/>);
  expect(screen.getByRole("status")).toHaveTextContent("BLOCK");
  fireEvent.click(screen.getByLabelText("Reuse the original payment key"));
  expect(screen.getByRole("status")).toHaveTextContent("PASS");
  expect(screen.getByText("20/20 passed")).toBeVisible();
  expect(screen.getByRole("link",{name:/Return home/})).toHaveAttribute("href",incidentDemo.home);
  expect(fetch).not.toHaveBeenCalled();
});

it("filters recurrence by candidate and drops stale results on invalid import",async()=>{
  const fetch=vi.fn(async()=>Response.json({enabled:true,history:[{at:1,failed:false,patterns:[
    {agent:"support-bot",title:"Tool failure during a refund",recurring:true,newVersions:{"support-v43":2,"support-v42":4}},
    {agent:"other",title:"Tool failure during a refund",recurring:true,newVersions:{"support-v43":9}}
  ]}]}));
  vi.stubGlobal("fetch",fetch);
  render(<CandidateVerification demo={false}/>);
  const upload=(data:unknown)=>fireEvent.change(screen.getByLabelText("Verification report"),{
    target:{files:[{size:200,text:async()=>JSON.stringify(data)}]}
  });
  upload(fixture("support-bot",true,simulate));
  expect(await screen.findByText(/2 fresh refund matches/)).toBeVisible();
  expect(fetch).toHaveBeenCalledWith("/api/autopilot",expect.objectContaining({cache:"no-store"}));
  upload({});
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(screen.queryByRole("status")).toBeNull();
});
