import { NextRequest,NextResponse } from "next/server";
import { forward } from "@/app/lib/forward";
export async function DELETE(req:NextRequest,{params}:{params:Promise<{sid:string}>}){
  const {sid}=await params;
  if(!/^[a-f0-9-]{36}$/.test(sid)) return NextResponse.json({detail:"Invalid schedule."},{status:400});
  return forward(req,"/api/study-history/"+sid);
}
