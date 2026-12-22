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

  async function fillCreate() {
    show(<Datasets />);
    await screen.findByRole("region", { name: "Dataset partners" });
    const form = screen.getByRole("form", { name: "Create dataset dataset.create" });
    fireEvent.change(within(form).getByLabelText(/Dataset name/), { target: { value: "suppliers" } });
    fireEvent.change(within(form).getByLabelText(/^Title/), { target: { value: "Suppliers" } });
    fireEvent.change(within(form).getByLabelText(/Audiences/), { target: { value: "sales" } });
    const submit = within(form).getByRole("button", { name: "Create dataset" }) as HTMLButtonElement;
    await waitFor(() => expect(submit.disabled).toBe(false));
    expect(within(form).queryByRole("button", { name: "Preview" })).toBeNull();
    return { form, submit };
  }

  function recordPosts() {
    const bodies: Array<Record<string, unknown>> = [];
    server.events.on("request:start", async ({ request }) => {
      if (request.method === "POST" && request.url.endsWith("/api/ops")) bodies.push((await request.clone().json()) as Record<string, unknown>);
    });
    return bodies;
  }

  it("creating a dataset: declined sends nothing", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const bodies = recordPosts();
    const { submit } = await fillCreate();
    fireEvent.click(submit);
    expect(confirm).toHaveBeenCalledTimes(1);
    await new Promise((r) => setTimeout(r, 50));
    expect(bodies).toEqual([]);
  });

  it("creating a dataset: accepted sends one apply request", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const bodies = recordPosts();
    const { form, submit } = await fillCreate();
    fireEvent.click(submit);
    expect(await within(form).findByText(/Applied/, undefined, { timeout: 4000 })).toBeTruthy();
    expect(bodies).toHaveLength(1);
    expect(bodies[0]).toMatchObject({ op: "dataset.create", dry_run: false, args: { dataset: "suppliers", title: "Suppliers", audiences: ["sales"] } });
  });

  it("stopping history sends confirm true after the dataset-specific warning", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const bodies = recordPosts();
    show(<Datasets />);
    const d = await screen.findByRole("region", { name: "Dataset partners" });
    const stop = within(d).getByRole("button", { name: "Stop history" }) as HTMLButtonElement;
    await waitFor(() => expect(stop.disabled).toBe(false));
    fireEvent.click(stop);
    expect(confirm).toHaveBeenCalledWith("Stop keeping history of partners? The stored history is deleted and cannot be restored.");
    expect(await within(d).findByText(/Applied/, undefined, { timeout: 4000 })).toBeTruthy();
    expect(bodies[0]).toMatchObject({ op: "dataset.set", dry_run: false, args: { dataset: "partners", history: false, confirm: true } });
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
