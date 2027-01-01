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

import Pipeline from "./Pipeline";

describe("Pipeline", () => {
  it("shows counters, failed jobs and the operations", async () => {
    show(<Pipeline />);
    expect(await screen.findByText("embedding failed")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Queue embeddings" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reindex documents" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Move" })).toBeTruthy();
  });

  it("names the stage of each failed job", async () => {
    show(<Pipeline />);
    expect(await screen.findByText("Index a document")).toBeTruthy();
    expect(screen.getByText("Index a record")).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: "Stage" })).toBeTruthy();
  });

  it("shows a job kind it does not know as it is", async () => {
    server.use(
      http.get("*/api/pipeline", () =>
        HttpResponse.json({
          failed: [{ id: 9, kind: "future_kind", attempts: 1, dead: false, last_error: "x", created_at: null, run_after: null }],
          jobs: { queued: 0, running: 0, done: 0, failed_retrying: 1, failed_dead: 0 }, oldest_queued_age_s: null, stuck_running: 0, records_without_chunks: 0,
        }),
      ),
    );
    show(<Pipeline />);
    expect(await screen.findByText("future_kind")).toBeTruthy();
  });

  it("asks for a confirm before it queues embeddings", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    show(<Pipeline />);
    const queue = (await screen.findByRole("button", { name: "Queue embeddings" })) as HTMLButtonElement;
    await waitFor(() => expect(queue.disabled).toBe(false));
    fireEvent.click(queue);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/Applied \(exit code 0\)/, undefined, { timeout: 4000 })).toBeTruthy();
  });

  it("shows the empty state", async () => {
    server.use(
      http.get("*/api/pipeline", () =>
        HttpResponse.json({ failed: [], jobs: { queued: 0, running: 0, done: 0, failed_retrying: 0, failed_dead: 0 }, oldest_queued_age_s: null, stuck_running: 0, records_without_chunks: 0 }),
      ),
    );
    show(<Pipeline />);
    expect(await screen.findByText("No failed jobs.")).toBeTruthy();
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/pipeline", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<Pipeline />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
