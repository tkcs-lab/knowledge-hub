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

import Usage from "./Usage";

describe("Usage", () => {
  it("shows days and top documents, and no query text", async () => {
    const { container } = show(<Usage />);
    expect(await screen.findByText("2026-12-10")).toBeTruthy();
    expect(screen.getByText("Partner price list")).toBeTruthy();
    expect(screen.getByText("Top documents")).toBeTruthy();
    for (const el of Array.from(container.querySelectorAll("*"))) {
      expect((el.textContent ?? "").toLowerCase()).not.toContain("query");
    }
    expect(screen.queryByText(/query/i)).toBeNull();
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/usage", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<Usage />);
    expect((await screen.findAllByRole("alert")).length).toBeGreaterThan(0);
  });
});
