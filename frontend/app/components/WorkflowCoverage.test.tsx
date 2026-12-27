import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { WorkflowCoverage } from "./WorkflowCoverage";

afterEach(() => vi.unstubAllGlobals());

it("filters the fictional 24 workflows and saves without inflating coverage", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<WorkflowCoverage demo />);
  expect(screen.getByText("67%")).toBeVisible();
  expect(screen.getAllByRole("row",{hidden:true})).toHaveLength(25);
  fireEvent.click(screen.getByText("Gaps"));
  expect(screen.getAllByRole("row",{hidden:true})).toHaveLength(9);
  const save = screen.getByText("Save disabled draft");
  expect(save).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(save);
  expect(screen.getByRole("status")).toHaveTextContent("Simulated draft saved");
  expect(screen.getByText("67%")).toBeVisible();
  fireEvent.click(screen.getByRole("button",{name:"New"}));
  expect(screen.getAllByRole("row",{hidden:true})).toHaveLength(5);
  fireEvent.click(screen.getByText("Reset demo"));
  expect(screen.queryByRole("status")).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

const group = {
  ref:"w1",agent:"Desk",agent_key:"a1",tools:3,title:"Refund",instruction:"Test retry.",
  count:2,prior:0,priority:"High",seeds:[],previous:false,tested:false,
};
const data = {scanned:3,baseline:0,groups:[group,{...group,ref:"w2",title:"Update",count:1}],
  audits:[{id:"audit1",agent_key:"a1",name:"Returns"},{id:"audit2",agent_key:"a2",name:"Flight"}]};
const response = (payload:unknown,ok=true)=>({ok,json:async()=>payload});

it("ties approval to one workflow and saves to the same agent only",async()=>{
  const fetch=vi.fn().mockResolvedValueOnce(response(data))
    .mockResolvedValueOnce(response({audit:"audit1",enabled:false}))
    .mockResolvedValue(response({...data,groups:[{...group,seeds:[{audit:"audit1",enabled:false,unchanged:true}]}]}));
  vi.stubGlobal("fetch",fetch);
  render(<WorkflowCoverage demo={false}/>);
  fireEvent.click(await screen.findByRole("checkbox"));
  expect(screen.queryByText("Flight")).toBeNull();
  expect(screen.queryByText("New")).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:/Update/}));
  expect(screen.getByText("Save disabled draft")).toBeDisabled();
  fireEvent.click(screen.getByRole("button",{name:/Refund/}));
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByText("Save disabled draft"));
  expect(await screen.findByRole("status")).toHaveTextContent("Disabled draft saved");
  await waitFor(()=>expect(fetch).toHaveBeenCalledTimes(3));
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ref:"w1",audit_id:"audit1"});
  expect(screen.queryByText("Save disabled draft")).toBeNull();
});

it("preserves the server's stale approval message after refresh",async()=>{
  vi.stubGlobal("fetch",vi.fn().mockResolvedValueOnce(response(data))
    .mockResolvedValueOnce(response({detail:"Workflow changed."},false)).mockResolvedValue(response(data)));
  render(<WorkflowCoverage demo={false}/>);
  fireEvent.click(await screen.findByRole("checkbox"));
  fireEvent.click(screen.getByText("Save disabled draft"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Workflow changed.");
  expect(screen.getByText("Save disabled draft")).toBeDisabled();
});
