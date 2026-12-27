import { NextRequest } from "next/server";
import { authHeaders } from "@/app/lib/auth";

export async function POST(req:NextRequest) {
  const api=process.env.TRACELY_API ?? "http://localhost:8000";
  const upstream=await fetch(api+"/api/agent-team",{
    method:"POST",cache:"no-store",signal:req.signal,
    headers:{...(await authHeaders()),"content-type":"application/json"},
    body:await req.text(),
  });
  return new Response(upstream.body,{
    status:upstream.status,
    headers:{"cache-control":"private, no-store, no-transform",
      "content-type":upstream.headers.get("content-type") ?? "application/json"},
  });
}
