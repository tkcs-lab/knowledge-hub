import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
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

import Groups from "./Groups";

describe("Groups", () => {
  it("shows groups with statistics, members, approvers and the directory", async () => {
    show(<Groups />);
    const sales = await screen.findByRole("region", { name: "Group sales" });
    expect(within(sales).getByText("Members: anna, bela")).toBeTruthy();
    expect(within(sales).getByText("Approvers: anna")).toBeTruthy();
    expect(within(sales).getByText("sales@example.com")).toBeTruthy();
    expect(within(sales).getByRole("table", { name: "Statistics of sales" })).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Group legacy" })).getByText("Archived")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Unarchive" })).toBeTruthy();
  });

  it("shows the classification and whether the database has it", async () => {
    show(<Groups />);
    const board = await screen.findByRole("region", { name: "Group board" });
    expect(within(board).getByText("Local only")).toBeTruthy();
    expect(within(board).getByText("Not applied yet")).toBeTruthy();
    const finance = screen.getByRole("region", { name: "Group finance" });
    expect(within(finance).getByText("Local only")).toBeTruthy();
    expect(within(finance).queryByText("Not applied yet")).toBeNull();
    const sales = screen.getByRole("region", { name: "Group sales" });
    expect(within(sales).queryByText("Local only")).toBeNull();
    expect(within(sales).queryByText("Not applied yet")).toBeNull();
  });

  it("shows the empty state", async () => {
    server.use(http.get("*/api/groups", () => HttpResponse.json({ config_sha256: null, groups: [], people: [] })));
    show(<Groups />);
    expect(await screen.findByText("No groups yet.")).toBeTruthy();
  });

  it("shows the error", async () => {
    server.use(http.get("*/api/groups", () => HttpResponse.json({ error: "internal", detail: "boom" }, { status: 500 })));
    show(<Groups />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
