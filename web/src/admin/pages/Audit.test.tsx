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

import Audit from "./Audit";

describe("Audit", () => {
  it("loads more with the keyset cursor", async () => {
    show(<Audit />);
    expect(await screen.findAllByText("signed_in")).toBeTruthy();
    expect(screen.getAllByRole("row")).toHaveLength(51);
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    await waitFor(() => expect(screen.getAllByRole("row")).toHaveLength(101));
  });

  it("filters by action", async () => {
    show(<Audit />);
    await screen.findAllByText("signed_in");
    fireEvent.change(screen.getByLabelText("Action"), { target: { value: "published" } });
    await waitFor(() => expect(screen.queryByText("signed_in")).toBeNull());
    expect((await screen.findAllByText("published")).length).toBeGreaterThan(0);
  });

  it("shows an empty state", async () => {
    server.use(http.get("*/api/audit", () => HttpResponse.json({ items: [], next: null })));
    show(<Audit />);
    expect(await screen.findByText("No audit events.")).toBeTruthy();
  });
});
