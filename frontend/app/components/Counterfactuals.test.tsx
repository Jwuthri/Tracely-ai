import {fireEvent,render,screen} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {Counterfactuals} from "./Counterfactuals";

afterEach(()=>vi.unstubAllGlobals());

it("ranks eight offline interventions and marks missing outcomes inconclusive",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<Counterfactuals demo/>);
  const branches=screen.getAllByRole("button");
  expect(branches).toHaveLength(8);
  expect(branches[0]).toHaveTextContent("Approval gate");
  fireEvent.click(screen.getByRole("button",{name:/Tool retry/}));
  expect(screen.getByText("Tool retry · Inconclusive")).toBeVisible();
  expect(screen.getByText("Changed · Unknown")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("requires new approval after a setting change and one comparison",async()=>{
  const run={id:"source",created:"2026-04-12",amount:145,status:"Blocked",request:"Refund",team:{Finance:{model:"test/desk",prompt:"Pay"}},steps:[{role:"Finance",choice:{tool:"refund"}}]};
  const control={status:"Blocked",reason:"Wrong amount."};
  const result={name:"New prompt",detail:"Revised",advice:"Review",pairs:[{control,test:{status:"Refunded",reason:"Success"}}]};
  const fetch=vi.fn().mockResolvedValueOnce(Response.json([run]))
    .mockResolvedValueOnce(Response.json({control,branches:[]})).mockResolvedValueOnce(Response.json(result));
  vi.stubGlobal("fetch",fetch);
  render(<Counterfactuals demo={false}/>);
  fireEvent.click(await screen.findByText(/Compare a model/));
  expect(screen.getByRole("link",{name:"Branch in Petri Time Travel"})).toHaveAttribute("href","/assurance?tab=world&recordings=1&demo=0&recording=source");
  const submit=screen.getByText("Compare three pairs");
  const approval=screen.getByLabelText(/I approve/);
  fireEvent.click(approval);
  fireEvent.change(screen.getByLabelText("Alternative prompt"),{target:{value:"Check amount"}});
  expect(submit).toBeDisabled();
  expect(fetch).toHaveBeenCalledTimes(2);
  fireEvent.click(approval);
  fireEvent.click(submit);
  expect(await screen.findByText("New prompt · Prevented")).toBeVisible();
  expect(submit).toBeDisabled();
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({recording:"source",change:{field:"prompt",index:0,value:"Check amount",budget:.25,approve:true}});
});
