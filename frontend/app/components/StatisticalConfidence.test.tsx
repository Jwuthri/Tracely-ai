import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { plan, signTest } from "@/app/lib/pairedConfidence";
import { StatisticalConfidence, StudyPlanner } from "./StatisticalConfidence";

afterEach(()=>vi.unstubAllGlobals());

it("tests exact sign tails, omits ties and handles the 500-trial limit",()=>{
  expect(signTest(0,0)).toBeNull();
  expect(signTest(5,0)?.verdict).toBe("Inconclusive");
  expect(signTest(6,0)?.p).toBe(.03125);
  expect(signTest(0,6)?.verdict).toBe("Regressed");
  expect(signTest(9,1)?.p).toBeCloseTo(22/1024);
  expect(signTest(250,250)?.p).toBe(1);
  expect(signTest(500,0)?.p).toBe(2**-499);
});

it("weights power by probability of tied groups and checks budget before starting",()=>{
  const perfect=plan(1,1);
  expect(perfect).toEqual({n:6,power:1});
  expect(plan(.25,.8)!.n).toBeGreaterThan(plan(1,.8)!.n);
  expect(plan(.05,.6)).toBeNull();
  render(<StudyPlanner unit={.01}/>);
  expect(screen.getByText(/Stop after/)).toBeVisible();
  fireEvent.change(screen.getByLabelText("Study budget (USD)"),{target:{value:"0.09"}});
  expect(screen.getByText(/Budget covers only 9 groups/)).toBeVisible();
  fireEvent.change(screen.getByLabelText(/USD per group/),{target:{value:""}});
  expect(screen.getByText(/Enter a positive/)).toBeVisible();
});

it("demonstrates inconclusive and significant results offline",()=>{
  const request=vi.fn();
  vi.stubGlobal("fetch",request);
  render(<StatisticalConfidence demo unit={0}/>);
  fireEvent.click(screen.getByText("Statistical confidence"));
  expect(screen.getByText("Inconclusive")).toBeVisible();
  fireEvent.change(screen.getByLabelText("Demo comparison size"),{target:{value:"100"}});
  expect(screen.getByText("Improved")).toBeVisible();
  fireEvent.click(screen.getByText("Swap releases"));
  expect(screen.getByText("Regressed")).toBeVisible();
  expect(request).not.toHaveBeenCalled();
});

it("applies a fixed sample cap with half the study budget per release",()=>{
  const apply=vi.fn();
  const options={cap:10,available:500,apply};
  const {rerender}=render(<StudyPlanner unit={0.01} runOptions={options}/>);
  expect(apply).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:/Apply limit/}));
  expect(apply).toHaveBeenCalledWith(plan(.25,.8)!.n,10);
  rerender(<StudyPlanner unit={0.01} runOptions={{...options,available:1}}/>);
  expect(screen.queryByRole("button",{name:/Apply limit/})).toBeNull();
});
