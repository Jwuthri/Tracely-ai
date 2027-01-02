"use client";

import { useEffect, useState } from "react";
import type { Connection } from "@/app/lib/assistant";

type Source = Connection["provider"];
type Status = {chatgpt:{enabled:boolean; connected:boolean; email?:string}; local:boolean};
type Model = {id:string; label:string};
const base = "/api/model-providers";
const welcomed = "tracely.chatgpt-welcome";
const settings = "/settings/api-keys#model-providers";
const labels = {local:"Local server",chatgpt:"ChatGPT plan"};
const usage = <a href="https://chatgpt.com/settings/usage" className="text-signal" target="_blank" rel="noreferrer">Manage usage ↗</a>;

async function request<T>(suffix="",init?:RequestInit):Promise<T> {
  const response = await fetch(base+suffix,{cache:"no-store",...init});
  const data = await response.json();
  if(!response.ok) throw Error(typeof data.detail==="string"?data.detail:"Unable to reach the model provider.");
  return data;
}

function message(error:unknown) {
  return error instanceof Error ? error.message : "Could not connect. Try again.";
}

function useModels() {
  const [models,setModels]=useState<Model[]>([]);
  const [source,setSource]=useState<Source>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  async function load(provider:Source) {
    setModels([]); setSource(provider); setBusy(true); setError("");
    try {
      const result=await request<{models:Model[]}>("/models?source="+provider);
      setModels(result.models);
      if(!result.models.length) setError("No available models. Check the connection and try again.");
    } catch(e) {setError(message(e));}
    finally {setBusy(false);}
  }
  return {models,source,busy,error,load};
}

function CheckModels({source}:{source:Source}) {
  const {models,busy,error,load}=useModels();
  return <>
    <button type="button" className="btn-ghost" disabled={busy} onClick={()=>load(source)}>
      {busy?"Checking…":"List models"}
    </button>
    {error && <p role="alert" className="w-full text-warn">{error}</p>}
    {!!models.length && <p role="status" className="w-full break-words text-fg-muted">
      {models.map(m=>m.label).join(" · ")}
    </p>}
  </>;
}

export function ModelProviders() {
  const [status,setStatus]=useState<Status>();
  const [feedback,setFeedback]=useState("");
  const [busy,setBusy]=useState(false);
  const [welcome,setWelcome]=useState(false);
  useEffect(()=>{
    const params=new URLSearchParams(window.location.search);
    const result=params.get("plan");
    if(result && ["connected","denied","failed"].includes(result)) {
      params.delete("plan");
      window.history.replaceState(null,"",window.location.pathname+(params.size?"?"+params:"")+window.location.hash);
    }
    request<Status>().then(s=>{
      setStatus(s);
      if(result==="connected" && s.chatgpt.connected) {
        // OpenAI asks for this notice once, not on every reconnect.
        if(localStorage.getItem(welcomed)) setFeedback("ChatGPT connected.");
        else {localStorage.setItem(welcomed,"1");setWelcome(true);}
      }
      if(result==="denied") setFeedback("Sign-in cancelled. No new connection saved.");
      if(result==="failed") setFeedback("Could not authorize ChatGPT plan usage. Check your account, workspace and permissions.");
    }).catch(e=>setFeedback(message(e)));
  },[]);

  async function connect() {
    setBusy(true); setFeedback("");
    try {
      const {hostname,port,protocol}=window.location;
      if(!["localhost","127.0.0.1"].includes(hostname) || protocol!=="http:") {
        throw Error("Open this installation over HTTP on localhost or 127.0.0.1 to sign in.");
      }
      const {url}=await request<{url:string}>("/connect",{
        method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({localhost:hostname==="localhost",port:Number(port||80)}),
      });
      if(new URL(url).origin!=="https://auth.openai.com") throw Error("Unexpected sign-in destination.");
      window.location.assign(url);
    } catch(e) {setFeedback(message(e));setBusy(false);}
  }

  async function disconnect() {
    setBusy(true);
    try {
      const {revoked}=await request<{revoked:boolean}>("",{method:"DELETE"});
      setStatus(s=>s && {...s,chatgpt:{enabled:true,connected:false}});
      setFeedback(revoked?"Disconnected.":"Cleared locally. Revocation was not confirmed. Disconnect Tracely in ChatGPT settings.");
    } catch(e) {setFeedback(message(e));}
    finally {setBusy(false);}
  }

  return <section className="card scroll-mt-6 overflow-hidden text-[13px]" id="model-providers">
    <h2 className="hairline px-4 py-3 font-semibold">Model providers</h2>
    <div className="space-y-4 p-5">
      <p className="leading-relaxed text-fg-muted">Choose a model beside the message box in <a className="text-signal" href="/assistant">Assistant</a> for read-only trace analysis. The selected provider receives your conversation and any trace evidence it requests. Scheduled jobs keep their existing provider.</p>
      {status && <>
        <div className="flex flex-wrap items-center gap-3">
          <div className="min-w-0 flex-1 basis-56">
            <h3 className="font-medium">ChatGPT plan</h3>
            <p className="break-words text-fg-muted">{status.chatgpt.connected?
              <>Connected {status.chatgpt.email} · {usage}</>:status.chatgpt.enabled?
              "Use your personal plan allowance or credits for eligible requests.":
              "Requires a self-hosted installation with local accounts and an encryption key."}</p>
          </div>
          {status.chatgpt.enabled && <button type="button" className="btn-ghost" disabled={busy} onClick={connect}>
            {status.chatgpt.connected?"Reconnect":"Continue with ChatGPT"}
          </button>}
          {status.chatgpt.connected && <>
            <button type="button" className="btn-ghost" disabled={busy} onClick={disconnect}>Disconnect</button>
            <CheckModels source="chatgpt"/>
          </>}
        </div>
        <div className="flex flex-wrap items-center gap-3 border-t border-line pt-4">
          <div className="min-w-0 flex-1 basis-56">
            <h3 className="font-medium">Local models</h3>
            <p className="text-fg-muted">{status.local?"Ollama, LM Studio or another compatible server.":"Set LOCAL_MODEL_BASE_URL on the self-hosted API server to use Ollama or LM Studio."}</p>
          </div>
          {status.local && <CheckModels source="local"/>}
        </div>
      </>}
      {feedback && <p role="status" className="text-fg-muted">{feedback}</p>}
      {welcome && <dialog ref={el=>{if(el && !el.open) el.showModal();}} onClose={()=>setWelcome(false)}
        aria-label="You’re using your ChatGPT plan" className="card m-auto max-w-sm space-y-4 p-5 text-fg backdrop:bg-black/60">
        <h3 className="font-semibold">You’re using your ChatGPT plan</h3>
        <p>Choosing a ChatGPT model in Assistant uses your plan allowance or credits. {usage}</p>
        <button type="button" className="btn-primary" onClick={()=>setWelcome(false)}>Got it</button>
      </dialog>}
    </div>
  </section>;
}

export function ProviderPicker({connection,choose,busy}:{
  connection?:Connection; choose:(c?:Connection)=>void; busy:boolean;
}) {
  const [open,setOpen]=useState(false);
  const [status,setStatus]=useState<Status>();
  const [failure,setFailure]=useState("");
  const {source,models,load,error,busy:loading}=useModels();
  async function toggle() {
    setOpen(!open);
    if(open) return;
    setFailure("");
    try {setStatus(await request<Status>());}
    catch(e) {setFailure(message(e));}
  }
  return <div className="mb-1 space-y-2 text-xs text-fg-muted">
    <div className="flex flex-wrap items-center gap-2">
      <button type="button" aria-expanded={open} disabled={busy} onClick={toggle}
        className="max-w-full truncate rounded-md px-2 py-1 hover:bg-ink-800 hover:text-fg">
        {connection?(connection.provider==="chatgpt"?"Using ChatGPT plan":"Local")+" · "+connection.model:"Workspace model"} ▾
      </button>
      {connection && <span>Read-only · Text only</span>}
      {connection?.provider==="chatgpt" && usage}
    </div>
    {open && <div className="space-y-2 rounded-lg border border-line p-3">
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="btn-ghost" disabled={busy||loading} onClick={()=>{choose();setOpen(false);}}>Use workspace default</button>
        {(["chatgpt","local"] as const).map(s=>(s==="local"?status?.local:status?.chatgpt?.connected) &&
          <button key={s} type="button" className="btn-ghost" disabled={busy||loading} onClick={()=>load(s)}>{labels[s]}</button>)}
        <a className="text-signal" href={settings}>Manage providers →</a>
      </div>
      {loading && <p role="status">Loading models…</p>}
      {(failure||error) && <p role="alert" className="text-warn">{failure||error}</p>}
      {source && !!models.length && <>
        <p>This sends the current conversation and requested trace data to {labels[source]}. Reopening this conversation restores its last model.</p>
        <select className="input w-full" disabled={busy} aria-label="Choose provider model" value=""
          onChange={e=>{choose({provider:source,model:e.target.value});setOpen(false);}}>
          <option value="" disabled>Choose a model</option>
          {models.map(m=><option key={m.id} value={m.id}>{m.label}</option>)}
        </select>
      </>}
    </div>}
  </div>;
}
