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

import OpForm from "./OpForm";

describe("OpForm", () => {
  const form = <OpForm op="documents.reprocess" fixed={{ all: true }} pollMs={5} />;

  it("keeps Apply disabled until a preview succeeded, then applies and shows exit code and output", async () => {
    show(form);
    const apply = screen.getByRole("button", { name: "Apply" }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText("Preview succeeded")).toBeTruthy();
    expect(screen.getByText(/\+documents\.reprocess/)).toBeTruthy();
    await waitFor(() => expect(apply.disabled).toBe(false));
    fireEvent.click(apply);
    expect(await screen.findByText(/Applied \(exit code 0\)/)).toBeTruthy();
    expect(apply.disabled).toBe(true);
  });

  it("disables Apply again when a field changes after the preview", async () => {
    show(<OpForm op="item.move" fields={[{ name: "id", label: "Item" }]} pollMs={5} />);
    fireEvent.change(screen.getByLabelText(/Item/), { target: { value: "rec:1" } });
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    await screen.findByText("Preview succeeded");
    const apply = screen.getByRole("button", { name: "Apply" }) as HTMLButtonElement;
    await waitFor(() => expect(apply.disabled).toBe(false));
    fireEvent.change(screen.getByLabelText(/Item/), { target: { value: "rec:2" } });
    expect(apply.disabled).toBe(true);
  });

  it("asks for a confirm on a previewless op and does nothing when declined", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    let posted = 0;
    server.use(http.post("*/api/ops", () => { posted += 1; return HttpResponse.json({ id: "a".repeat(32), state: "running" }); }));
    show(<OpForm op="key.revoke" fixed={{ id: "abcdefghij" }} previewless confirmText="Sure?" submitLabel="Revoke" pollMs={5} />);
    expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    expect(confirm).toHaveBeenCalledWith("Sure?");
    expect(posted).toBe(0);
  });

  it("shows the panel's detail text when the request fails", async () => {
    server.use(http.post("*/api/ops", () => HttpResponse.json({ error: "forbidden", detail: "not an admin" }, { status: 403 })));
    show(form);
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect((await screen.findByRole("alert")).textContent).toContain("not an admin");
  });
});
