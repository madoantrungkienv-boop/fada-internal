import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router";

export function nativePath(path:string):string {
  if (path==="/" || path.startsWith("/jobs/board")) return "/work";
  if (path.startsWith("/job/")) return path.replace("/job/","/work/tasks/");
  if (path.startsWith("/jobs/projects")) return "/work/projects";
  if (path.startsWith("/ai/agents")) return path.replace("/ai/agents","/agents");
  if (path.startsWith("/ai/skills")) return path.replace("/ai/skills","/skills");
  if (path.startsWith("/ai/channel")) return path.replace("/ai/channel","/channels");
  if (path.startsWith("/ai")) return path.replace("/ai","/work/ai");
  return ({"/account":"/work/account","/report":"/work/report","/team":"/work/members","/integrations":"/channels?view=company"} as Record<string,string>)[path] ?? path;
}

export function useFadaData<T>(route:string, includeSearch=true) {
  const location=useLocation();
  const [revision,setRevision]=useState(0);
  const key=route+(includeSearch?location.search:"");
  const [result,setResult]=useState<{key:string;data:T|null;error:string}>({key,data:null,error:""});
  useEffect(()=>{
    const controller=new AbortController();
    fetch("/v1/fada/"+key,{signal:controller.signal}).then(async response=>{
      if (response.status===401) {
        window.location.assign("/join");
        return;
      }
      if (!response.ok) throw new Error(response.status===403?"Bạn chưa có quyền xem mục này.":"Không tải được dữ liệu.");
      const data=await response.json() as T;
      if(!controller.signal.aborted)setResult({key,data,error:""});
    }).catch(error=>{if(!controller.signal.aborted)setResult({key,data:null,error:error.message});});
    return ()=>controller.abort();
  },[key,revision]);
  return {data:result.key===key?result.data:null,error:result.key===key?result.error:"",reload:()=>setRevision(value=>value+1)};
}

export function useAction(reload:()=>void, stayOnTask?:string) {
  const navigate=useNavigate();
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const [invite,setInvite]=useState("");
  async function send(path:string, data:Record<string,string>) {
    setBusy(true);
    setMessage("");
    setInvite("");
    try {
      const response=await fetch(path,{method:"POST",headers:{"X-Fada-Client":"native"},body:new URLSearchParams(data)});
      const kind=response.headers.get("Content-Type")??"";
      if(!response.ok) {
        const text=await response.text();
        const parsed=new DOMParser().parseFromString(text,"text/html");
        throw new Error(parsed.querySelector('[role="status"]')?.textContent?.trim()
          ||parsed.querySelector('h1')?.textContent||"Thao tác chưa thực hiện được.");
      }
      let notice="Đã lưu.";
      if(kind.includes("application/json")) {
        const {location,invite,message}=await response.json() as {location?:string;invite?:string;message?:string};
        if(invite)setInvite(invite);
        if(message)notice=message;
        if(location?.startsWith("https://") || location?.startsWith("/join")) window.location.assign(location);
        else if(location && nativePath(location)!==stayOnTask) navigate(nativePath(location));
      }
      reload();
      setMessage(notice);
    } catch(error) {setMessage(error instanceof Error?error.message:"Thao tác chưa thực hiện được.");}
    finally {setBusy(false);}
  }
  return {busy,message,invite,send};
}
