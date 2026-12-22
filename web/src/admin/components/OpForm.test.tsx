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
    const preview = (await screen.findByRole("button", { name: "Preview" })) as HTMLButtonElement;
    await waitFor(() => expect(preview.disabled).toBe(false));
    fireEvent.click(preview);
    expect(await screen.findByText("Preview succeeded")).toBeTruthy();
    expect(screen.getByText(/\+documents\.reprocess/)).toBeTruthy();
    await waitFor(() => expect(apply.disabled).toBe(false));
    fireEvent.click(apply);
    expect(await screen.findByText(/Applied \(exit code 0\)/)).toBeTruthy();
    expect(apply.disabled).toBe(true);
  });

  it("disables Apply again when a field changes after the preview", async () => {
    show(<OpForm op="member.add" fields={[{ name: "id", label: "Item" }]} pollMs={5} />);
    fireEvent.change(screen.getByLabelText(/Item/), { target: { value: "rec:1" } });
    const preview = screen.getByRole("button", { name: "Preview" }) as HTMLButtonElement;
    await waitFor(() => expect(preview.disabled).toBe(false));
    fireEvent.click(preview);
    await screen.findByText("Preview succeeded");
    const apply = screen.getByRole("button", { name: "Apply" }) as HTMLButtonElement;
    await waitFor(() => expect(apply.disabled).toBe(false));
    fireEvent.change(screen.getByLabelText(/Item/), { target: { value: "rec:2" } });
    expect(apply.disabled).toBe(true);
  });

  it("asks for a confirm on an op without preview and does nothing when declined", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    let posted = 0;
    server.use(http.post("*/api/ops", () => { posted += 1; return HttpResponse.json({ id: "a".repeat(32), state: "running" }); }));
    show(<OpForm op="key.revoke" fixed={{ id: "abcdefghij" }} confirmText="Sure?" submitLabel="Revoke" pollMs={5} />);
    const revoke = screen.getByRole("button", { name: "Revoke" }) as HTMLButtonElement;
    await waitFor(() => expect(revoke.disabled).toBe(false));
    expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
    fireEvent.click(revoke);
    expect(confirm).toHaveBeenCalledWith("Sure?");
    expect(posted).toBe(0);
  });

  it("uses a default confirm text that lists the arguments, then applies when accepted", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    show(<OpForm op="jobs.retry" fixed={{ ids: ["a", "b"] }} submitLabel="Retry" pollMs={5} />);
    const retry = screen.getByRole("button", { name: "Retry" }) as HTMLButtonElement;
    await waitFor(() => expect(retry.disabled).toBe(false));
    fireEvent.click(retry);
    expect(confirm).toHaveBeenCalledWith("Retry? This applies at once; there is no preview.\nids: a, b");
    expect(await screen.findByText(/Applied \(exit code 0\)/)).toBeTruthy();
  });

  it("keeps both buttons disabled and says why when the capabilities cannot be read", async () => {
    server.use(http.get("*/api/me", () => HttpResponse.json({ error: "boom", detail: "down" }, { status: 500 })));
    show(form);
    expect((await screen.findByRole("alert")).textContent).toContain("Could not read the panel's capabilities");
    expect((screen.getByRole("button", { name: "Apply" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Preview" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows the panel's detail text when the request fails", async () => {
    server.use(http.post("*/api/ops", () => HttpResponse.json({ error: "forbidden", detail: "not an admin" }, { status: 403 })));
    show(form);
    const preview = (await screen.findByRole("button", { name: "Preview" })) as HTMLButtonElement;
    await waitFor(() => expect(preview.disabled).toBe(false));
    fireEvent.click(preview);
    expect((await screen.findByRole("alert")).textContent).toContain("not an admin");
  });
});
