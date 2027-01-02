import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

function redirect(url: URL) {
  return NextResponse.redirect(url, { status: 303, headers: {
    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
  }});
}

export async function GET(req: NextRequest) {
  const host = req.headers.get("host") ?? "";
  const loopback = /^(localhost|127\.0\.0\.1)(:\d{1,5})?$/.exec(host);
  if (!loopback) return new Response("Use the loopback address to connect.", {status:400});
  const query = req.nextUrl.searchParams;
  const state = query.get("state") ?? "";
  // OpenAI requires a numeric loopback redirect. Return to the original host for its session cookie.
  if (loopback[1] === "127.0.0.1" && state.startsWith("l.")) {
    const relay = new URL("http://localhost"+(loopback[2] ?? "")+"/api/model-providers/callback");
    relay.search = query.toString();
    return redirect(relay);
  }
  const result = new URL("http://"+host+"/settings/api-keys");
  const denied = query.has("error");
  const response = await fetch(API+"/api/model-providers/callback", {
    method:"POST", cache:"no-store",
    headers:{...await authHeaders(),"Content-Type":"application/json"},
    body:JSON.stringify({state,code:denied?"":query.get("code")??"",client_id:query.get("client_id")??""}),
  }).catch(()=>null);
  result.searchParams.set("plan",response?.ok?"connected":denied?"denied":"failed");
  result.hash = "model-providers";
  return redirect(result);
}
