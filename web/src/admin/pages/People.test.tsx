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

import People from "./People";

describe("People", () => {
  it("lists people with their groups", async () => {
    show(<People />);
    expect(await screen.findByText("anna@example.com")).toBeTruthy();
    const row = screen.getByText("bela").closest("tr") as HTMLElement;
    expect(within(row).getByText("sales")).toBeTruthy();
  });

  it("applies member.add only after a preview", async () => {
    const bodies: { op: string; dry_run: boolean; args: Record<string, unknown> }[] = [];
    server.use(
      http.post("*/api/ops", async ({ request }) => {
        const b = (await request.clone().json()) as (typeof bodies)[number];
        bodies.push(b);
        return HttpResponse.json({ id: "a".repeat(32), state: "done" });
      }),
      http.get("*/api/ops/:id", ({ params }) =>
        HttpResponse.json({
          id: String(params.id), op: "member.add", dry_run: false, state: "done", started_at: "2026-12-10T08:00:00Z",
          finished_at: "2026-12-10T08:00:01Z", exit_code: 0, ok: true, restart_expected: false, output: "member.add: ok\n",
        }),
      ),
    );
    show(<People />);
    await screen.findByText("anna@example.com");
    const form = screen.getByRole("form", { name: "Add member member.add" });
    fireEvent.change(within(form).getByLabelText(/Group/), { target: { value: "sales" } });
    fireEvent.change(within(form).getByLabelText(/Login/), { target: { value: "cili" } });
    const apply = within(form).getByRole("button", { name: "Add member" }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    const preview = within(form).getByRole("button", { name: "Preview" }) as HTMLButtonElement;
    await waitFor(() => expect(preview.disabled).toBe(false));
    fireEvent.click(preview);
    expect(await within(form).findByText("Preview succeeded")).toBeTruthy();
    await waitFor(() => expect(apply.disabled).toBe(false));
    fireEvent.click(apply);
    expect(await within(form).findByText(/Applied/)).toBeTruthy();
    expect(bodies.map((b) => b.dry_run)).toEqual([true, false]);
    expect(bodies[1]).toMatchObject({ op: "member.add", args: { group: "sales", login: "cili" } });
  });

  it("shows the empty state", async () => {
    server.use(http.get("*/api/groups", () => HttpResponse.json({ config_sha256: null, groups: [], people: [] })));
    show(<People />);
    expect(await screen.findByText("No people yet.")).toBeTruthy();
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/groups", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<People />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
