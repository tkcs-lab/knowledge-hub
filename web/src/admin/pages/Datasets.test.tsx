import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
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

import Datasets from "./Datasets";

describe("Datasets", () => {
  it("shows columns and every dataset operation", async () => {
    show(<Datasets />);
    const d = await screen.findByRole("region", { name: "Dataset partners" });
    expect(within(d).getByText("gold, silver")).toBeTruthy();
    for (const name of ["Save settings", "Keep history", "Stop history", "Add column", "Rename column", "Set choices", "Mark filterable", "Drop column"]) {
      expect(within(d).getByRole("button", { name })).toBeTruthy();
    }
    expect(within(d).getByLabelText(/Max outdated percent/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Create dataset" })).toBeTruthy();
  });

  it("previews set_choices", async () => {
    show(<Datasets />);
    const d = await screen.findByRole("region", { name: "Dataset partners" });
    const form = within(d).getByRole("form", { name: "Set choices dataset.set_choices" });
    fireEvent.change(within(form).getByLabelText(/^Column/), { target: { value: "tier" } });
    fireEvent.change(within(form).getByLabelText(/Choices/), { target: { value: "gold, silver, bronze" } });
    fireEvent.click(within(form).getByRole("button", { name: "Preview" }));
    expect(await within(form).findByText("Preview succeeded", undefined, { timeout: 4000 })).toBeTruthy();
  });

  it("shows the empty state", async () => {
    server.use(http.get("*/api/datasets", () => HttpResponse.json({ datasets: [] })));
    show(<Datasets />);
    expect(await screen.findByText("No datasets yet.")).toBeTruthy();
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/datasets", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<Datasets />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
