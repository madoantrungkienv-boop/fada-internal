import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { Outlet } from "react-router";
import { AppLayout } from "@/components/layout/app-layout";
import { useAuthStore } from "@/stores/use-auth-store";
import { markSetupSkipped } from "@/lib/setup-skip";

type Session = { email: string; displayName: string; lead: boolean; owner:boolean; role:"owner"|"lead"|"member"; gatewayUser:string; gatewayTenant:string; companyWorkspace:boolean; nativeWork?:boolean };
const FadaSession = createContext<(Session & {refresh:()=>void}) | null>(null);
export const useFadaSession = () => useContext(FadaSession);

export function FadaSessionProvider({children}:{children:ReactNode}) {
  const [user,setUser] = useState<Session|null>(null);
  const [ready,setReady] = useState(false);
  const [version,setVersion] = useState(0);
  useEffect(() => {
    for(const key of ["goclaw:auth","goclaw:token","goclaw:userId","goclaw:senderID"])localStorage.removeItem(key);
    const controller=new AbortController();
    fetch("/v1/fada/session",{signal:controller.signal}).then(async (response)=>{
      if (response.ok) {
        const session=await response.json() as Session;
        if(controller.signal.aborted)return;
        const auth=useAuthStore.getState();
        if(!auth.fadaAuthenticated||auth.userId!==session.gatewayUser) {
          localStorage.setItem("goclaw:tenant_id","fada");
          localStorage.setItem("goclaw:tenant_hint","fada");
          markSetupSkipped({tenantId:session.gatewayTenant,userId:session.gatewayUser});
          auth.setTenantSelected(true);
          auth.setFadaSession(session.gatewayUser);
        }
        setUser(session);
      } else if(response.status===401&&!controller.signal.aborted) {
        useAuthStore.getState().logout();
        setUser(null);
      }
    }).catch(()=>undefined).finally(()=>{if(!controller.signal.aborted)setReady(true);});
    return ()=>controller.abort();
  }, [version]);
  return <FadaSession.Provider value={user&&{...user,refresh:()=>setVersion(value=>value+1)}}>{ready&&children}</FadaSession.Provider>;
}

export function FadaLayout() {
  return <AppLayout><Outlet /></AppLayout>;
}
