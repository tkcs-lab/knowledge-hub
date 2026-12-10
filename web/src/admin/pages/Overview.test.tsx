import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "../../shared/api/client";
import { adminServer as server } from "../../shared/mocks/server";

// openapi-fetch keeps the fetch it finds when the client is created: patch it first.
await vi.hoisted(async () => {
  const { adminServer } = await import("../../shared/mocks/server");
  adminServer.listen();
});

afterEach(() => {
  server.resetHandlers();
  queryClient.clear();
  vi.restoreAllMocks();
});
afterAll(() => server.close());

function show(ui: React.ReactNode) {
  return render(
    <MantineProvider>
      <QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>
    </MantineProvider>,
  );
}

import Overview from "./Overview";

describe("Overview", () => {
  it("shows the checks, counters, drift and digest", async () => {
    show(<Overview />);
    expect(await screen.findByText("kh.yaml is valid")).toBeTruthy();
    expect(screen.getByText("Policy drift")).toBeTruthy();
    expect(screen.getByText("Failing")).toBeTruthy();
    expect(await screen.findByText("Failed, dead")).toBeTruthy();
    expect(await screen.findByText("0".repeat(64))).toBeTruthy();
  });

  it("shows an empty state", async () => {
    server.use(http.get("*/api/health", () => HttpResponse.json({ checks: [], generated_at: "x" })));
    show(<Overview />);
    expect(await screen.findByText("No health checks.")).toBeTruthy();
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/health", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<Overview />);
    expect((await screen.findAllByRole("alert")).length).toBeGreaterThan(0);
  });
});
