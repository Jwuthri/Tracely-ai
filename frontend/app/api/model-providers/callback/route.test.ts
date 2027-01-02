// @vitest-environment node
import {afterEach,expect,it,vi} from "vitest";
import {NextRequest} from "next/server";
import {GET} from "./route";

vi.mock("@/app/lib/auth",()=>({authHeaders:async()=>({Authorization:"Bearer session"})}));
afterEach(()=>vi.unstubAllGlobals());

function callback(host:string,params:string) {
  return GET(new NextRequest("http://"+host+"/api/model-providers/callback?"+params,{headers:{host}}));
}

it("returns only to the original loopback host and removes the code before rendering settings",async()=>{
  const fetcher=vi.fn().mockResolvedValue(Response.json({connected:true}));
  vi.stubGlobal("fetch",fetcher);
  const params="state=l.abc&code=temporary&client_id=id";
  expect((await callback("untrusted.test",params)).status).toBe(400);
  const relay=await callback("127.0.0.1:3000",params);
  expect(relay.headers.get("location")).toBe("http://localhost:3000/api/model-providers/callback?"+params);
  expect(fetcher).not.toHaveBeenCalled();
  const response=await callback("localhost:3000",params);
  expect(response.headers.get("location")).toBe("http://localhost:3000/settings/api-keys?plan=connected#model-providers");
  expect(response.headers.get("referrer-policy")).toBe("no-referrer");
  expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual({code:"temporary",state:"l.abc",client_id:"id"});
});

it("does not submit a code on denial",async()=>{
  const fetcher=vi.fn().mockResolvedValue(new Response(null,{status:409}));
  vi.stubGlobal("fetch",fetcher);
  const response=await callback("127.0.0.1:3000","state=i.abc&error=access_denied&code=ignore");
  expect(response.headers.get("location")).toContain("plan=denied");
  expect(JSON.parse(fetcher.mock.calls[0][1].body).code).toBe("");
});
