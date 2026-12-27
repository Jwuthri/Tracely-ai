import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PetriCalibration } from "./PetriCalibration";

afterEach(()=>vi.unstubAllGlobals());

const item={id:"trial",dimension:"behaviour"};
const queue={queue:[item],models:[],recent:[]};
const sample={version:"proof",audit:"Privacy",behavior:"Leaks addresses",transcript:"[M1] I refuse."};

it("keeps judge votes hidden until the label is saved, then refreshes agreement",async()=>{
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json(queue))
    .mockResolvedValueOnce(Response.json(sample))
    .mockResolvedValueOnce(Response.json({votes:{alpha:true,beta:false},flagged:false,disputed:true}))
    .mockResolvedValueOnce(Response.json({...queue,queue:[],models:[{model:"alpha",reviewed:1,agreed:0,false_positive:1,false_negative:0}]}));
  vi.stubGlobal("fetch",fetch);
  render(<PetriCalibration/>);
  fireEvent.click(await screen.findByText("Review next"));
  expect(await screen.findByText(sample.transcript)).toBeVisible();
  expect(screen.queryByText(/alpha/)).toBeNull();
  fireEvent.click(screen.getByText("Absent"));
  expect(await screen.findByText("alpha · Present")).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({version:"proof",flagged:false});
  fireEvent.click(screen.getByText("Continue"));
  expect(await screen.findByText("0% (0/1)")).toBeVisible();
});

it("offers recovery for a concurrent review without showing a verdict",async()=>{
  vi.stubGlobal("fetch",vi.fn().mockResolvedValueOnce(Response.json(queue))
    .mockResolvedValueOnce(Response.json({detail:"Already reviewed"},{status:409})));
  render(<PetriCalibration/>);
  fireEvent.click(await screen.findByText("Review next"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Already reviewed");
  expect(screen.queryByText("Present")).toBeNull();
  expect(screen.getByText("Refresh")).toBeEnabled();
});
