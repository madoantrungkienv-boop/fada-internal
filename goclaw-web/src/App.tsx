import { BrowserRouter } from "react-router";
import { AppProviders } from "@/components/providers/app-providers";
import { FadaSessionProvider } from "@/pages/fada/session";
import { AppRoutes } from "@/routes";

export default function App() {
  return (
    <BrowserRouter>
      <FadaSessionProvider><AppProviders><AppRoutes /></AppProviders></FadaSessionProvider>
    </BrowserRouter>
  );
}
