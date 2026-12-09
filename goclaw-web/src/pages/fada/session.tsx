import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { Outlet } from "react-router";
import { AppLayout } from "@/components/layout/app-layout";
import { useAuthStore } from "@/stores/use-auth-store";

type Session = { email: string; displayName: string; lead: boolean; gatewayUser:string; gatewayTenant:string };
const FadaSession = createContext<(Session & {refresh:()=>void}) | null>(null);
export const useFadaSession = () => useContext(FadaSession);

export function FadaSessionProvider({children}:{children:ReactNode}) {
  const [user,setUser] = useState<Session|null>(null);
  const [ready,setReady] = useState(false);
  const [version,setVersion] = useState(0);
  useEffect(() => {
    const controller=new AbortController();
    fetch("/v1/fada/session",{signal:controller.signal}).then(async (response)=>{
      if (response.ok) {
        const session=await response.json() as Session;
        if(controller.signal.aborted)return;
        const auth=useAuthStore.getState();
        if(!session.lead&&(auth.token!=="fada-session"||auth.userId!==session.gatewayUser)) {
          auth.logout();
          localStorage.setItem("goclaw:tenant_id","fada");
          localStorage.setItem("goclaw:tenant_hint","fada");
          localStorage.setItem("goclaw:setup_skipped:"+session.gatewayTenant+":"+session.gatewayUser,"1");
          auth.setTenantSelected(true);
          auth.setCredentials("fada-session",session.gatewayUser);
        } else if(session.lead&&auth.token==="fada-session") {
          auth.logout();
        }
        setUser(session);
      }
    }).catch(()=>undefined).finally(()=>{if(!controller.signal.aborted)setReady(true);});
    return ()=>controller.abort();
  }, [version]);
  return <FadaSession.Provider value={user&&{...user,refresh:()=>setVersion(value=>value+1)}}>{ready&&children}</FadaSession.Provider>;
}

export function FadaLayout() {
  return <AppLayout><Outlet /></AppLayout>;
}
