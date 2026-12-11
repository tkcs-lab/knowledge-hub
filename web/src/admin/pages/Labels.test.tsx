import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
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

import Labels from "./Labels";

describe("Labels", () => {
  it("lists labels and marks the facet prefixes", async () => {
    show(<Labels />);
    const alpha = (await screen.findByText("product:alpha")).closest("tr") as HTMLElement;
    expect(await within(alpha).findByText("Facet")).toBeTruthy();
    const internal = screen.getByText("internal").closest("tr") as HTMLElement;
    expect(within(internal).queryByText("Facet")).toBeNull();
    expect(within(internal).getByText("Archived")).toBeTruthy();
    expect(within(internal).getByRole("button", { name: "Unarchive" })).toBeTruthy();
  });

  it("shows the empty state", async () => {
    server.use(http.get("*/api/labels", () => HttpResponse.json({ config_sha256: null, labels: [] })));
    show(<Labels />);
    expect(await screen.findByText("No labels yet.")).toBeTruthy();
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/labels", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<Labels />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
