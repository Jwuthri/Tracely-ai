import {fireEvent, render, screen} from "@testing-library/react";
import {afterEach,expect,it,vi} from "vitest";
import {MutationTesting} from "./MutationTesting";

afterEach(()=>vi.unstubAllGlobals());

it("repairs nine demo misses without a request and exports the improved suite",()=>{
  const fetch=vi.fn();
  vi.stubGlobal("fetch",fetch);
  render(<MutationTesting demo/>);
  expect(screen.getByRole("status")).toHaveTextContent("31 of 40 detected");
  fireEvent.click(screen.getByText("Add address check"));
  expect(screen.getByRole("status")).toHaveTextContent("39 of 40 detected");
  fireEvent.click(screen.getByRole("button",{name:/Over the limit 1 · Missed/}));
  expect(screen.getByText(/101 requested/)).toBeVisible();
  fireEvent.click(screen.getByText("Set refund limit to $100"));
  expect(screen.getByRole("status")).toHaveTextContent("100%");
  const url=screen.getByRole("link",{name:/Download rules/}).getAttribute("href")!;
  const rules=JSON.parse(decodeURIComponent(url.split(",")[1]));
  expect(rules[2].maximum).toBe(100);
  expect(rules[4].tool).toBe("update_address");
  fireEvent.click(screen.getByText("Reset demo"));
  expect(screen.getByText("9 missed")).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

it("evaluates imported rules and clears results on edits",async()=>{
  const fetch=vi.fn().mockResolvedValue({ok:true,json:async()=>({
    total:40,detected:0,inconclusive:40,rows:[{fault:"approval",index:0,verdict:"Inconclusive",baseline:"UNKNOWN",mutant:"UNKNOWN",findings:[{rule:1,reason:"Tool unavailable",evidence:[]}]}]
  })});
  vi.stubGlobal("fetch",fetch);
  render(<MutationTesting demo={false}/>);
  fireEvent.click(screen.getByText("Edit rules and fixture names"));
  const input=screen.getByLabelText("Safety rules JSON");
  const rules=[{kind:"unique",tool:"charge",field:"order_id"}];
  fireEvent.change(input,{target:{value:JSON.stringify(rules)}});
  fireEvent.click(screen.getByText("Run 40 mutations"));
  expect(await screen.findByText(/Rule 1 · Tool unavailable/)).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[0][1].body).rules).toEqual(rules);
  fireEvent.change(input,{target:{value:"{"}});
  expect(screen.queryByRole("status")).toBeNull();
  fireEvent.click(screen.getByText("Run 40 mutations"));
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(1);
});
