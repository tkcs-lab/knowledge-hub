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

import { queue } from "../../shared/mocks/admin/processing";
import EnhancementQueue, { waitText } from "./EnhancementQueue";

const withControl = (patch: object, items = queue.items) =>
  http.get("*/api/enhancement/queue", () => HttpResponse.json({ ...queue, control: { ...queue.control, ...patch }, items }));

describe("Queue state", () => {
  it("shows the state, counts, oldest wait and the rows", async () => {
    show(<EnhancementQueue />);
    expect(await screen.findByText("Partner price list")).toBeTruthy();
    expect(screen.getByText("6 min")).toBeTruthy();
    expect(screen.getByText("Oldest wait")).toBeTruthy();
    expect(screen.getByText(/Admission: on/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Pause" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("reads an absent runtime as waiting, never as failed", async () => {
    server.use(withControl({}, [queue.items[0]]));
    show(<EnhancementQueue />);
    expect((await screen.findAllByText("Waiting for the model runtime")).length).toBeGreaterThan(0);
    expect(screen.queryByText(/failed/i)).toBeNull();
  });

  it("keeps Drained, Converter stopped and Model server not confirmed as separate lines", async () => {
    server.use(withControl({ drained: true, paused: true, converter_child: "unknown", upstream_unconfirmed: 2, upstream_last: "2026-12-10T08:00:00Z", admission: "off" }));
    show(<EnhancementQueue />);
    expect(await screen.findByText(/^Drained:/)).toBeTruthy();
    expect(screen.getByText(/^Converter stop not confirmed/)).toBeTruthy();
    expect(screen.queryByText(/^Converter stopped/)).toBeNull();
    expect(screen.getByText(/^Model server not confirmed: 2 runs/)).toBeTruthy();
    expect(screen.getByText(/^Admission: off/)).toBeTruthy();
    expect(screen.getByText("This says nothing about the memory or the load of the model server.")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/model server is free|server is idle/i);
  });

  it("says Converter stopped only when the converter confirmed it", async () => {
    server.use(withControl({ drained: true, paused: true, converter_child: "terminated" }));
    show(<EnhancementQueue />);
    expect(await screen.findByText(/^Converter stopped:/)).toBeTruthy();
    expect(screen.getByText(/^Model server: every run/)).toBeTruthy();
  });

  it("disables the controls that do nothing", async () => {
    server.use(withControl({ paused: true, drained: true }));
    show(<EnhancementQueue />);
    const pause = (await screen.findByRole("button", { name: "Pause" })) as HTMLButtonElement;
    expect(pause.disabled).toBe(true);
    await waitFor(() => expect((screen.getByRole("button", { name: "Resume" }) as HTMLButtonElement).disabled).toBe(false));
  });

  it("shows loading, empty and error states", async () => {
    server.use(withControl({ waiting: 0, running: 0, not_queued: 0, counts: {}, oldest_wait_seconds: 0 }, []));
    const view = show(<EnhancementQueue />);
    expect(screen.getByLabelText("Loading")).toBeTruthy();
    expect(await screen.findByText("No enhancement requests.")).toBeTruthy();
    expect(screen.getByText("nothing waits")).toBeTruthy();
    view.unmount();
    queryClient.clear();
    server.use(http.get("*/api/enhancement/queue", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<EnhancementQueue />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });

  it("asks before it cancels a request and sends its id", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    show(<EnhancementQueue />);
    const cancel = (await screen.findByRole("button", { name: "Cancel" })) as HTMLButtonElement;
    await waitFor(() => expect(cancel.disabled).toBe(false));
    fireEvent.click(cancel);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/Applied \(exit code 0\)/, undefined, { timeout: 4000 })).toBeTruthy();
  }, 15000);

  it("formats the wait", () => {
    expect(waitText(0)).toBe("nothing waits");
    expect(waitText(45)).toBe("45 s");
    expect(waitText(340)).toBe("6 min");
    expect(waitText(10800)).toBe("3 h");
  });
});
