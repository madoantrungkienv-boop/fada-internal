import { BrowserRouter } from "react-router";
import { AppProviders } from "@/components/providers/app-providers";
import { FadaSessionProvider } from "@/pages/fada/session";
import { AppRoutes } from "@/routes";

export default function App() {
  return (
    <BrowserRouter>
      <AppProviders>
        <FadaSessionProvider><AppRoutes /></FadaSessionProvider>
      </AppProviders>
    </BrowserRouter>
  );
}
