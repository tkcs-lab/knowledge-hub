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

import Keys from "./Keys";

describe("Keys", () => {
  it("lists keys, offers revoke on active ones and a create note", async () => {
    show(<Keys />);
    expect(await screen.findByText("n8n sales")).toBeTruthy();
    expect(screen.getByText("Create keys with kh key create.")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Revoke" }).length).toBe(1);
    expect(screen.queryByRole("button", { name: /create/i })).toBeNull();
  });

  it("revokes after a confirm", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    show(<Keys />);
    const revoke = (await screen.findByRole("button", { name: "Revoke" })) as HTMLButtonElement;
    await waitFor(() => expect(revoke.disabled).toBe(false));
    fireEvent.click(revoke);
    expect(await screen.findByText(/Applied/, undefined, { timeout: 4000 })).toBeTruthy();
  });

  it("shows the empty state", async () => {
    server.use(http.get("*/api/keys", () => HttpResponse.json({ items: [] })));
    show(<Keys />);
    expect(await screen.findByText("No hub keys yet.")).toBeTruthy();
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/keys", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<Keys />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
