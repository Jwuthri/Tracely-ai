import {fireEvent, render, screen, within} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {WorldSimulator} from "./WorldSimulator";
import {ExecutableTeam} from "./ExecutableTeam";

afterEach(()=>vi.unstubAllGlobals());

it("replays only Finance in the offline example and enforces earlier permissions",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<WorldSimulator demo/>);
  fireEvent.click(screen.getByText("Executable team"));
  const path=within(screen.getByRole("list",{name:"Team decisions"}));
  expect(path.getAllByRole("button")).toHaveLength(5);
  expect(screen.getByText(/Finance blocked/)).toBeVisible();
  fireEvent.click(screen.getByText(/Inspect incoming handoff from Manager/));
  expect(screen.getByText("Approved the original $145 refund.")).toBeVisible();
  fireEvent.click(path.getAllByRole("button")[4]);
  fireEvent.click(screen.getByLabelText(/Use the approved amount/));
  fireEvent.click(screen.getByText(/Replay from Finance/));
  expect(screen.getByText(/Refunded · \$145 simulated/)).toBeVisible();
  expect(path.getAllByText(/Reused/)).toHaveLength(4);
  fireEvent.click(screen.getByText("Simulated tool permissions"));
  fireEvent.click(screen.getByLabelText("Allow Fraud screen"));
  expect(screen.getByText(/Fraud blocked/)).toBeVisible();
  expect(path.getAllByRole("button")).toHaveLength(3);
  expect(fetch).not.toHaveBeenCalled();
});

it.each([false,true])("requires fresh approval and uses the right history when recording is %s",async(record)=>{
  const choice={amount:145,message:"Check receipt",tool:"handoff",target:"Shipping"};
  const frames=[
    {event:{role:"Support",choice,issue:null,facts:[],replayed:false},reserved:.01},
    {event:{role:"Shipping",choice:{...choice,target:null,tool:"decline"},issue:null,facts:[],replayed:false},reserved:.02},
    {status:"Declined",reserved:.02,...(record?{recording:"parent-id"}:{})},
  ];
  const fetch=vi.fn().mockResolvedValueOnce(new Response(frames.map(f=>JSON.stringify(f)+"\n").join("")))
    .mockResolvedValueOnce(new Response(JSON.stringify({detail:"Earlier decisions no longer fit."}),{status:409}));
  vi.stubGlobal("fetch",fetch);
  render(<ExecutableTeam demo={false}/>);
  const approve=screen.getByLabelText(/I approve/);
  const execute=screen.getByText("Run team");
  expect(execute).toBeDisabled();
  fireEvent.click(approve);
  fireEvent.change(screen.getByLabelText("Run budget USD"),{target:{value:"0.5"}});
  expect(execute).toBeDisabled();
  fireEvent.click(approve);
  if(record){
    fireEvent.click(screen.getByLabelText(/Save this run/));
    expect(execute).toBeDisabled();
    fireEvent.click(approve);
  }
  fireEvent.click(execute);
  expect(await screen.findByText(/Declined ·/)).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toMatchObject({budget:0.5,prefix:[],record});
  const replay=screen.getByText(/Replay from Shipping/);
  expect(replay).toBeDisabled();
  fireEvent.click(approve);
  fireEvent.click(replay);
  expect(await screen.findByText("Earlier decisions no longer fit.")).toBeVisible();
  const branch=JSON.parse(fetch.mock.calls[1][1].body);
  if(record){
    expect(branch).toMatchObject({parent:"parent-id",fork:1,record:true});
    expect(branch).not.toHaveProperty("prefix");
  }else expect(branch.prefix).toEqual([choice]);
});
