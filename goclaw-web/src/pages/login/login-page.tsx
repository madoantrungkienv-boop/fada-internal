import { useFadaSession } from "@/pages/fada/session";
import { Navigate } from "react-router";
import { LoginLayout } from "./login-layout";

export function LoginPage() {
  const session=useFadaSession();
  if(session)return <Navigate to="/work" replace/>;
  return <LoginLayout subtitle="Hệ thống nội bộ Fada">
    <a className="text-primary underline" href="/join">Đăng nhập Fada</a>
  </LoginLayout>;
}
