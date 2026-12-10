import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

const adminModes = new Set(["admin", "admin-mock"]);

// Admin client routes have no file extension: answer them with admin.html,
// in the dev server and in `vite preview`.
function adminFallback(): Plugin {
  const rewrite = (server: {
    middlewares: { use: (fn: (req: { url?: string }, res: unknown, next: () => void) => void) => void };
  }) => {
    server.middlewares.use((req, _res, next) => {
      const path = (req.url ?? "/").split("?")[0] ?? "/";
      const last = path.split("/").pop() ?? "";
      if (!last.includes(".")) {
        const query = (req.url ?? "").includes("?") ? "?" + (req.url ?? "").split("?").slice(1).join("?") : "";
        req.url = "/admin.html" + query;
      }
      next();
    });
  };
  return {
    name: "kh-admin-fallback",
    configureServer: rewrite,
    configurePreviewServer: rewrite,
  };
}

export default defineConfig(({ mode }) => {
  const admin = adminModes.has(mode);
  const outDir =
    mode === "admin" ? "dist/admin" : mode === "mock" ? "dist/mock" : mode === "admin-mock" ? "dist/mock-admin" : "dist/reader";
  return {
    plugins: [react(), ...(admin ? [adminFallback()] : [])],
    build: {
      outDir,
      emptyOutDir: true,
      assetsDir: "assets",
      manifest: true,
      rollupOptions: { input: admin ? "admin.html" : "index.html" },
    },
    test: {
      environment: "jsdom",
      setupFiles: ["./vitest.setup.ts"],
      include: ["src/**/*.test.tsx", "src/**/*.test.ts"],
    },
  };
});
