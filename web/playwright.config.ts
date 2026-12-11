import { defineConfig } from "@playwright/test";

const server = (mode: string, outDir: string, port: number) => ({
  command: `npx vite build --mode ${mode} && npx vite preview --mode ${mode} --outDir ${outDir} --port ${port} --strictPort`,
  url: `http://localhost:${port}`,
  reuseExistingServer: false,
  timeout: 180_000,
});

export default defineConfig({
  testDir: "e2e",
  webServer: [server("mock", "dist/mock", 5199), server("admin-mock", "dist/mock-admin", 5198)],
  projects: [
    {
      name: "desktop",
      testIgnore: /admin.*\.spec\.ts$/,
      use: { baseURL: "http://localhost:5199", viewport: { width: 1280, height: 800 } },
    },
    {
      name: "phone",
      testIgnore: /admin.*\.spec\.ts$/,
      use: { baseURL: "http://localhost:5199", viewport: { width: 390, height: 844 } },
    },
    {
      name: "desktop-admin",
      testMatch: /admin.*\.spec\.ts$/,
      use: { baseURL: "http://localhost:5198", viewport: { width: 1280, height: 800 } },
    },
    {
      name: "phone-admin",
      testMatch: /admin.*\.spec\.ts$/,
      use: { baseURL: "http://localhost:5198", viewport: { width: 390, height: 844 } },
    },
  ],
});
