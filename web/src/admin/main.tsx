import "../shared/security/install";
import "@mantine/core/styles.css";
import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";
import { adminApi, queryClient } from "../shared/api/client";
import { unwrap } from "../shared/api/errors";
import { queryKeys } from "../shared/api/queries";
import { isMock } from "../shared/mocks/mode";
import { BrandingProvider } from "../shared/theme/BrandingProvider";
import { AdminRoutes } from "./routes";

async function start() {
  if (isMock()) {
    const { startMocks } = await import("../shared/mocks/browser");
    await startMocks();
  }
  const root = document.getElementById("root");
  if (!root) throw new Error("#root missing");
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <BrandingProvider
          queryKey={queryKeys.admin.uiConfig}
          loadConfig={async () => unwrap(await adminApi.GET("/api/ui/config"))}
        >
          <BrowserRouter>
            <AdminRoutes />
          </BrowserRouter>
        </BrandingProvider>
      </QueryClientProvider>
    </StrictMode>,
  );
}

void start();
