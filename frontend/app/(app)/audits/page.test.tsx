import { beforeEach, expect, it, vi } from "vitest";
import AuditsPage from "./page";

const mock = vi.hoisted(() => ({ getJson: vi.fn(), getAudits: vi.fn() }));
vi.mock("@/app/lib/api", () => ({ ...mock, getAgents: async () => [], getAuditCatalog: async () => ({}) }));
vi.mock("@/app/components/AuditsManager", () => ({AuditsManager: () => null}));

const samples = {
  audits: [{id:"support", name:"Support", dimensions:[{kind:"behaviour", name:"privacy"}]}],
  findings: [{id:1,audit:"support",dimensions:["privacy"]},{id:2,audit:"travel",dimensions:["privacy"]}],
  report: {runs:[{id:1}]}, schedules: []
};
const page = (params: Record<string,string>) => AuditsPage({searchParams: Promise.resolve(params)});
beforeEach(() => {
  mock.getAudits.mockReset().mockResolvedValue([]);
  mock.getJson.mockReset().mockImplementation(async path => path === "/api/audit-demo" ? samples : {runs:[]});
});

it("shows an isolated walkthrough before the first audit, with a live opt-out", async () => {
  expect((await page({})).props).toMatchObject({demo:true,tab:"overview",composing:false});
  expect((await page({demo:"0"})).props).toMatchObject({demo:false,report:{runs:[]}});
  expect((await page({new:"1",demo:"1"})).props).toMatchObject({demo:false,composing:true,tab:"audits"});
});
it("does not mix live and demo findings", async () => {
  mock.getAudits.mockResolvedValue([{name:"Custom"}]);
  expect((await page({})).props.demo).toBe(false);
  const result = await page({demo:"1",tab:"findings",audit:"support",risk:"privacy"});
  expect(result.props.findings).toEqual([samples.findings[0]]);
  expect(result.props.cell).toBe("Support · privacy");
  expect(mock.getJson).not.toHaveBeenCalledWith("/api/audit-inbox");
});
