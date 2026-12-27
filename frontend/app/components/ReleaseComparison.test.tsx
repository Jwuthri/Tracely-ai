import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReleaseComparison } from "./ReleaseComparison";

const baseline = {name:"Support", audit:"support", id:"one", model:"before", version:"v1", total:20,
  flagged:1, ci:[0,.2], usd:1.5, latency_ms:null, seconds:3};
const candidate = {...baseline, id:"two", model:"after", version:"v2", flagged:2, latency_ms:500};
const runs = [baseline, candidate, {...baseline, audit:"other", id:"three"}, {...candidate, id:"four", total:10}];
const report = {baseline, candidate, advice:"Hold", distinct:5, target_changed:true,
  dimensions:[{name:"privacy_leak", new:1, resolved:0, persistent:1, clean:18}],
  changes:[{name:"privacy_leak", change:"new", trial:4, left:"a",right:"b"},
           {name:"privacy_leak", change:"persistent",trial:9,left:"c",right:"d"}]};
const response = (value:unknown,ok=true) => ({ok,json:async () => value});
const open = () => fireEvent.click(screen.getByRole("button",{name:/Compare releases/}));
const choose = async () => {
  fireEvent.change(await screen.findByLabelText("Baseline"),{target:{value:"one"}});
  fireEvent.change(screen.getByLabelText("Candidate"),{target:{value:"two"}});
};
afterEach(() => vi.unstubAllGlobals());

it("loads eligible runs on demand and links each changed behaviour to both trials", async () => {
  const request = vi.fn().mockResolvedValueOnce(response(runs)).mockResolvedValueOnce(response(report));
  vi.stubGlobal("fetch",request);
  render(<ReleaseComparison/>);
  expect(request).not.toHaveBeenCalled();
  open();
  expect(await screen.findByLabelText("Candidate")).toBeDisabled();
  expect(screen.getAllByRole("option")).toHaveLength(4);
  await choose();
  expect(await screen.findByText("Hold")).toBeVisible();
  expect(request.mock.calls[1][0]).toBe("/api/release-comparison?baseline=one&candidate=two");
  expect(screen.getByText(/\+5 pp flagged/)).toBeVisible();
  expect(screen.getByText("Unavailable")).toBeVisible();
  expect(screen.getByText("500 ms")).toBeVisible();
  expect(screen.getAllByText("95% interval · 0% – 20%")).toHaveLength(2);
  fireEvent.click(screen.getByRole("button",{name:/privacy leak · 1 new/}));
  expect(screen.getByText("Trial 4")).toBeVisible();
  expect(screen.getByText("Baseline ↗")).toHaveAttribute("href","/audits/support/runs/one?rollout=a");
  expect(screen.getByText("Candidate ↗")).toHaveAttribute("href","/audits/support/runs/two?rollout=b");
  fireEvent.click(screen.getByRole("button",{name:/1 persistent/}));
  expect(screen.getByText("Trial 9")).toBeVisible();
  expect(screen.queryByText("Trial 4")).toBeNull();
  fireEvent.change(screen.getByLabelText("Baseline"),{target:{value:"two"}});
  expect(screen.getByLabelText("Candidate")).toHaveValue("");
  expect(screen.queryByText("Hold")).toBeNull();
});

it("cancels a comparison when the baseline changes", async () => {
  const request = vi.fn().mockResolvedValueOnce(response(runs)).mockReturnValue(new Promise(() => {}));
  vi.stubGlobal("fetch",request);
  render(<ReleaseComparison/>);
  open();
  await choose();
  await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
  fireEvent.change(screen.getByLabelText("Baseline"),{target:{value:"two"}});
  expect(request.mock.calls[1][1].signal.aborted).toBe(true);
});

it("explains mismatched trials and refuses a result for another candidate", async () => {
  vi.stubGlobal("fetch",vi.fn().mockResolvedValueOnce(response(runs))
    .mockResolvedValueOnce(response({detail:"Different seeds"},false))
    .mockResolvedValueOnce(response({...report,candidate:baseline})));
  render(<ReleaseComparison/>);
  open();
  await choose();
  expect(await screen.findByRole("alert")).toHaveTextContent("Different seeds");
  fireEvent.click(screen.getByText("Retry"));
  expect(await screen.findByText(/don’t match/)).toBeVisible();
  expect(screen.queryByText("Hold")).toBeNull();
});

it("guides workspaces with no two measurements of the same audit", async () => {
  vi.stubGlobal("fetch",vi.fn().mockResolvedValue(response([baseline,runs[2],runs[3]])));
  render(<ReleaseComparison/>);
  open();
  expect(await screen.findByText(/Finish two healthy Measure runs/)).toBeVisible();
  expect(screen.queryByRole("combobox")).toBeNull();
});

it("separates improvement from a release hold and links mixed repeats", async () => {
  const evidence={lower:7,higher:0,tied:3,repeated:10,
    unstable:[{trial:7,baseline:2,candidate:1,total:2,left:"first",right:"second"}]};
  vi.stubGlobal("fetch",vi.fn().mockResolvedValueOnce(response(runs))
    .mockResolvedValueOnce(response({...report,evidence})));
  render(<ReleaseComparison/>);
  open();
  await choose();
  expect(await screen.findByText("Hold")).toBeVisible();
  expect(screen.getByText("Improved")).toBeVisible();
  fireEvent.click(screen.getByText(/Mixed verdicts/));
  expect(screen.getByText(/Candidate 1\/2/)).toHaveAttribute("href","/audits/support/runs/two?rollout=second");
  fireEvent.click(screen.getByText("Sample size and budget"));
  expect(screen.getByLabelText(/USD per group/)).toHaveValue(.3);
});
