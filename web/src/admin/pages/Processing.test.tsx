import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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

import Processing from "./Processing";

describe("Processing", () => {
  it("lists renditions, filters by state and opens diagnostics", async () => {
    show(<Processing />);
    expect(await screen.findByText("Partner price list (scanned)")).toBeTruthy();
    expect(screen.getByText("Broken scan")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Diagnostics" })[1]);
    expect(await screen.findByText(/convert timed out/)).toBeTruthy();
  });

  it("applies the state filter to the request", async () => {
    let seen: string | null = null;
    server.use(
      http.get("*/api/renditions", ({ request }) => {
        seen = new URL(request.url).searchParams.get("state");
        return HttpResponse.json({ items: [], next: null });
      }),
    );
    show(<Processing />);
    fireEvent.click(await screen.findByPlaceholderText("All states"));
    fireEvent.click(await screen.findByRole("option", { name: "failed", hidden: true }));
    await waitFor(() => expect(seen).toBe("failed"));
  });

  it("shows the empty state", async () => {
    server.use(http.get("*/api/renditions", () => HttpResponse.json({ items: [], next: null })));
    show(<Processing />);
    expect(await screen.findByText("No renditions.")).toBeTruthy();
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/renditions", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<Processing />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
