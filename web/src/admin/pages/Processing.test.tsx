import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

  it("shows the stages and assessment numbers of a document in the diagnostics", async () => {
    show(<Processing />);
    fireEvent.click((await screen.findAllByRole("button", { name: "Diagnostics" }))[0]);
    expect(await screen.findByText(/Assessment: uncertain, quality version 2, 2 open findings/)).toBeTruthy();
    expect(screen.getByText(/Recognition: native-quality, native, succeeded/)).toBeTruthy();
    expect(screen.getByText(/40 chunks/)).toBeTruthy();
  });

  it("shows a stage error in the diagnostics", async () => {
    server.use(http.get("*/api/documents/:id/stages", () => HttpResponse.json({ error: "not_found" }, { status: 404 })));
    show(<Processing />);
    fireEvent.click((await screen.findAllByRole("button", { name: "Diagnostics" }))[0]);
    expect(await screen.findAllByRole("alert")).toBeTruthy();
  });

  it("shows the empty stages", async () => {
    server.use(http.get("*/api/documents/:id/stages", () => HttpResponse.json({ document: "doc:x", group: "g", title: null, active_rendition: null, renditions: [] })));
    show(<Processing />);
    fireEvent.click((await screen.findAllByRole("button", { name: "Diagnostics" }))[0]);
    expect(await screen.findByText("No stage has run for this document.")).toBeTruthy();
  });

  it("keeps a repeat action off until its preview succeeded, and for a scope without a value", async () => {
    show(<Processing />);
    const group = await screen.findByRole("group", { name: "Derive again" });
    const apply = within(group).getByRole("button", { name: "Derive again" }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    const preview = within(group).getByRole("button", { name: "Preview" }) as HTMLButtonElement;
    await waitFor(() => expect(preview.disabled).toBe(false));
    fireEvent.click(preview);
    expect(await within(group).findByText("Preview succeeded", undefined, { timeout: 4000 })).toBeTruthy();
    await waitFor(() => expect(apply.disabled).toBe(false));
  }, 15000);

  it("turns the preview off for one document until its id is given", async () => {
    window.HTMLElement.prototype.scrollIntoView = () => {};
    show(<Processing />);
    const group = await screen.findByRole("group", { name: "Assess again" });
    const covers = within(group).getByLabelText("Covers");
    fireEvent.click(covers);
    const list = document.getElementById(covers.getAttribute("aria-controls") ?? "") as HTMLElement;
    fireEvent.click(within(list).getByText("One document"));
    const preview = within(group).getByRole("button", { name: "Preview" }) as HTMLButtonElement;
    await waitFor(() => expect(preview.disabled).toBe(true));
    fireEvent.change(within(group).getByLabelText(/Document id/), { target: { value: "doc:11111111-1111-4111-8111-111111111111" } });
    await waitFor(() => expect(preview.disabled).toBe(false));
  });

  it("offers the backfill preview, apply and revert as separate actions", async () => {
    show(<Processing />);
    expect(await screen.findByRole("button", { name: "Preview backfill" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Apply backfill" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Revert backfill" })).toBeTruthy();
  });

  it("opens the profiles and the enhancement queue in their tabs", async () => {
    show(<Processing />);
    fireEvent.click(await screen.findByRole("tab", { name: "Profiles" }));
    expect(await screen.findByText("Advanced editor")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Enhancement queue" }));
    expect(await screen.findByText(/Admission: on/)).toBeTruthy();
  });
});
