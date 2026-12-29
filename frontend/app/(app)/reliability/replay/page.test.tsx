import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import Page from "./page";
import { getTrace } from "@/app/lib/api";

vi.mock("@/app/lib/api",()=>({getTrace:vi.fn()}));

it("keeps the incident isolated and links each side of the investigation",async()=>{
  render(await Page({searchParams:Promise.resolve({demo:"1",trace:"live"})}));
  expect(getTrace).not.toHaveBeenCalled();
  expect(screen.getByText(/INC-204/)).toBeVisible();
  expect(screen.getByRole("link",{name:/Benchmark judges/})).toHaveAttribute("href","/calibration?view=benchmark&demo=1");
  expect(screen.getByRole("link",{name:/Investigation/})).toHaveAttribute("href","/findings?tab=investigate&autopilot=1&demo=1");
});

it("loads a workspace trace and keeps raw payloads off the replay page",async()=>{
  vi.mocked(getTrace).mockResolvedValueOnce({trace_id:"live",scores:[],eval_verdict:null,
    spans:[{type:"TOOL",level:"INFO",name:"ship",input:"private data",output:"secret",
      span_id:"a",parent_span_id:"",agent_id:"a",agent_run_id:"",turn_id:"",model_id:"",
      step_name:"",metadata:{},status_message:"",start_time:"2026-04-01",end_time:null,
      latency_ms:null,tokens:0,cost:0}]});
  const {container}=render(await Page({searchParams:Promise.resolve({trace:"live"})}));
  expect(getTrace).toHaveBeenCalledWith("live");
  expect(screen.getByRole("option",{name:"1. ship"})).toBeInTheDocument();
  expect(container.textContent).not.toMatch(/private data|secret|INC-204/);
});
