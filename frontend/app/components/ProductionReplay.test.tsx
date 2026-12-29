import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { branch, capture, demoTimeline, policies, regression, replay } from "@/app/lib/productionReplay";
import { ProductionReplay } from "./ProductionReplay";

const tool={type:"TOOL",input:"private",name:"refund",agent_id:"support",start_time:"2026-05-04",level:"INFO"};
it("orders model and tool spans without retaining prompts or arguments",()=>{
  const timeline=capture([tool,{...tool,type:"GENERATION",start_time:"2026-05-01"},
    {...tool,type:"CHAIN"},tool,{...tool,agent_id:"billing"},{...tool,input:"different"},
    {...tool,input:null},{...tool,input:null}]);
  expect(timeline[0].label).toBe("Model decision");
  expect(timeline.map(e=>e.op)).toEqual([0,1,1,2,3,4,5]);
  expect(JSON.stringify(timeline)).not.toContain("private");
});
it("preserves the prefix, branches at a model and recovers the receipt",()=>{
  expect(replay(demoTimeline,branch(0)).repeats).toBe(1);
  const fixed=regression(demoTimeline,{...branch(2),policy:policies[1]});
  expect(fixed.expected.steps).toEqual(["Decision","Lost","Decision","Reused","Decision"]);
  expect(fixed.expected.calls).toBe(1);
  expect(JSON.stringify(fixed)).not.toContain("Refund");
  expect(()=>regression(demoTimeline,{...branch(4),policy:policies[1]})).toThrow();
});
it("keeps outcomes conservative for errors, permissions and fabricated memory",()=>{
  expect(replay(demoTimeline,{...branch(2),policy:policies[2]}).outcome).toBe("Review");
  expect(replay(demoTimeline,{...branch(2),deny:true}).steps.slice(3)).toEqual(["Denied","Unreached"]);
  expect(replay(demoTimeline,{...branch(3),response:"Service offline"}).outcome).toBe("Uncertain");
  const invented={...branch(0),policy:policies[4],memory:"Receipt confirmed"} as const;
  expect(()=>regression(demoTimeline,invented)).toThrow();
  expect(()=>replay([],branch(0))).toThrow();
  expect(()=>replay(demoTimeline,branch(5))).toThrow();
});
it("can forget a successful receipt and repeat the action",()=>{
  const events=capture([tool,tool]);
  const remembered={...branch(1),policy:policies[4]};
  expect(replay(events,remembered).calls).toBe(1);
  expect(replay(events,{...remembered,memory:"Clear receipt"}).repeats).toBe(1);
});
it("loads five alternative timelines and compares a new branch without writes",()=>{
  render(<ProductionReplay events={demoTimeline} demo/>);
  expect(screen.getAllByRole("row")).toHaveLength(7);
  expect(screen.getByText("Check ledger · Completed")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"Deny retry"}));
  expect(screen.getByText("Deny retry · Blocked")).toBeVisible();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.change(screen.getByLabelText("Prompt instruction"),{target:{value:policies[1]}});
  fireEvent.click(screen.getByText("Replay from step 3"));
  expect(screen.getByText("Branch 6 · Completed")).toBeVisible();
  expect(screen.getByText("Export regression JSON")).toBeVisible();
});
it("starts from production without example edits",()=>{
  render(<ProductionReplay events={capture([tool,tool])} demo={false}/>);
  expect(screen.getByText("Original · Repeated call")).toBeVisible();
  expect(screen.queryByText("Export regression JSON")).toBeNull();
  fireEvent.click(screen.getByText("Replay from step 1"));
  expect(screen.getByText("Branch 1 · Completed")).toBeVisible();
});
