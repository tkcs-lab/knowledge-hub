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

import * as directory from "../../shared/mocks/admin/directory";
import Datasets from "./Datasets";

/** The dropdown a MultiSelect input controls (the page holds several). */
async function listOf(input: HTMLElement): Promise<HTMLElement> {
  await waitFor(() => expect(input.getAttribute("aria-controls")).toBeTruthy());
  const list = document.getElementById(input.getAttribute("aria-controls") ?? "");
  if (!list) throw new Error("no list");
  return list;
}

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
    const audiences = within(form).getByRole("combobox", { name: /Audiences/ });
    fireEvent.click(audiences);
    fireEvent.click(within(await listOf(audiences)).getByRole("option", { name: "sales", hidden: true }));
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

  it("dropping a column names the dataset in the warning and sends confirm true", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const bodies = recordPosts();
    show(<Datasets />);
    const d = await screen.findByRole("region", { name: "Dataset partners" });
    fireEvent.change(within(d).getByLabelText(/Column to drop/), { target: { value: "region" } });
    const drop = within(d).getByRole("button", { name: "Drop column" }) as HTMLButtonElement;
    await waitFor(() => expect(drop.disabled).toBe(false));
    fireEvent.click(drop);
    expect(confirm).toHaveBeenCalledWith("Drop this column of partners? Its values are deleted and cannot be restored.");
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ op: "dataset.drop_column", dry_run: false, args: { dataset: "partners", column: "region", confirm: true } });
  });

  it("deleting a dataset previews, asks to confirm and sends the digest and the saved-queries choice", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const bodies = recordPosts();
    show(<Datasets />);
    const d = await screen.findByRole("region", { name: "Dataset partners" });
    fireEvent.click(within(d).getByLabelText("Also delete saved queries"));
    const form = within(d).getByRole("form", { name: /Delete dataset dataset\.delete/ });
    const preview = within(form).getByRole("button", { name: "Preview" }) as HTMLButtonElement;
    await waitFor(() => expect(preview.disabled).toBe(false));
    fireEvent.click(preview);
    await within(form).findByText("Preview succeeded", undefined, { timeout: 4000 });
    const del = within(form).getByRole("button", { name: "Delete dataset" }) as HTMLButtonElement;
    await waitFor(() => expect(del.disabled).toBe(false));
    fireEvent.click(del);
    expect(confirm).toHaveBeenCalledWith("Delete partners with its rows, history and mirrored records? This cannot be undone.");
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toMatchObject({
      op: "dataset.delete", dry_run: false, preview_digest: "a".repeat(64),
      args: { dataset: "partners", delete_saved_queries: true },
    });
  });

  it("shows the empty state", async () => {
    server.use(http.get("*/api/datasets", () => HttpResponse.json({ datasets: [], audience_options: [], rules: directory.datasets.rules })));
    show(<Datasets />);
    expect(await screen.findByText("No datasets yet.")).toBeTruthy();
  });

  it("only the active groups are offered as audiences", async () => {
    server.use(http.get("*/api/datasets", () => HttpResponse.json({ ...directory.datasets, audience_options: ["sales"] })));
    show(<Datasets />);
    await screen.findByRole("region", { name: "Dataset partners" });
    const form = screen.getByRole("form", { name: "Create dataset dataset.create" });
    const audiences = within(form).getByRole("combobox", { name: /Audiences/ });
    fireEvent.click(audiences);
    const list = within(await listOf(audiences));
    expect(list.getByRole("option", { name: "sales", hidden: true })).toBeTruthy();
    expect(list.queryByRole("option", { name: "mgmt", hidden: true })).toBeNull();
  });

  it("states the rules from the panel in Create, Settings and Add column", async () => {
    server.use(
      http.get("*/api/datasets", () =>
        HttpResponse.json({ ...directory.datasets, rules: { ...directory.datasets.rules, name_max: 12, column_max: 20 } }),
      ),
    );
    show(<Datasets />);
    const d = await screen.findByRole("region", { name: "Dataset partners" });
    const create = screen.getByRole("form", { name: "Create dataset dataset.create" });
    expect(within(create).getByText(/at most 12 characters\. It cannot be changed later\./)).toBeTruthy();
    expect(within(create).getByText("0/200")).toBeTruthy();
    expect(within(create).getByText("Active groups from kh.yaml. Their members can read the dataset's rows.")).toBeTruthy();
    const settings = within(d).getByRole("form", { name: "Save settings dataset.set" });
    expect(within(settings).getByText("0/200")).toBeTruthy();
    expect(within(d).getByText(/at most 20 characters\./)).toBeTruthy();
  });

  it("Invalid dataset name: a hyphen, a double or a trailing underscore is flagged and not sent", async () => {
    const bodies = recordPosts();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { form, submit } = await fillCreate();
    for (const bad of ["my-set", "my__set", "my_set_", "1set"]) {
      fireEvent.change(within(form).getByLabelText(/Dataset name/), { target: { value: bad } });
      expect(within(form).getByText("Use the characters and length described above.")).toBeTruthy();
      expect(within(form).getByLabelText(/Dataset name/).getAttribute("aria-invalid")).toBe("true");
      expect(submit.disabled).toBe(true);
    }
    fireEvent.change(within(form).getByLabelText(/Dataset name/), { target: { value: "my_set" } });
    expect(submit.disabled).toBe(false);
    expect(bodies).toEqual([]);
  });

  it("Description too long: 200 characters go through, 201 do not", async () => {
    const { form, submit } = await fillCreate();
    const desc = within(form).getByLabelText(/Description/);
    fireEvent.change(desc, { target: { value: "x".repeat(200) } });
    expect(submit.disabled).toBe(false);
    fireEvent.change(desc, { target: { value: "x".repeat(201) } });
    expect(within(form).getByText("At most 200 characters.")).toBeTruthy();
    expect(submit.disabled).toBe(true);
  });

  it("Add column: a column name that breaks the rule is flagged", async () => {
    show(<Datasets />);
    const d = await screen.findByRole("region", { name: "Dataset partners" });
    const form = within(d).getByRole("form", { name: "Add column dataset.add_column" });
    const input = within(form).getByLabelText(/New column name/);
    fireEvent.change(input, { target: { value: "Amount" } });
    expect(input.getAttribute("aria-invalid")).toBe("true");
    fireEvent.change(input, { target: { value: "amount" } });
    expect(input.getAttribute("aria-invalid")).not.toBe("true");
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/datasets", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<Datasets />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
