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

import Authority from "./Authority";

describe("Authority", () => {
  it("shows categories, policies and the drift badge", async () => {
    show(<Authority />);
    expect((await screen.findAllByText("operational")).length).toBeGreaterThan(0);
    expect(screen.getByText("0.7")).toBeTruthy();
    expect(await screen.findByText("sales-leads")).toBeTruthy();
    expect(screen.getAllByText("Drift").length).toBeGreaterThan(0);
  });

  it("shows no Drift badge when in sync", async () => {
    const { policies } = await import("../../shared/mocks/admin/reads");
    server.use(http.get("*/api/policies", () => HttpResponse.json({ ...policies, in_sync: true })));
    show(<Authority />);
    expect(await screen.findByText("sales-leads")).toBeTruthy();
    expect(screen.queryByText("Drift")).toBeNull();
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/authority", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<Authority />);
    expect((await screen.findAllByRole("alert")).length).toBeGreaterThan(0);
  });
});
