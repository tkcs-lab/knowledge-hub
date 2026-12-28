import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "../../shared/api/client";
import { http, HttpResponse } from "msw";
import { reviewRows } from "../../shared/mocks/hub/reviews";
import { people } from "../../shared/mocks/hub/session";
import { server } from "../../shared/mocks/server";
import Reviews from "./Reviews";

// openapi-fetch keeps the fetch it finds when the client is created: patch it first.
await vi.hoisted(async () => {
  const { server } = await import("../../shared/mocks/server");
  server.listen();
});

afterEach(() => {
  server.resetHandlers();
  localStorage.clear();
  queryClient.clear();
});
afterAll(() => server.close());

function renderList(person: string) {
  localStorage.setItem("kh-mock-person", person);
  render(
    <MantineProvider>
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <Reviews />
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  );
}

describe("Reviews", () => {
  it("shows StatusPage 403 to a reader", async () => {
    renderList("reader");
    expect(await screen.findByText("You cannot open this page.")).toBeTruthy();
  });

  it("lists the pending revisions with the extraction badge and a link", async () => {
    renderList("approver");
    const link = await screen.findByRole("link", { name: "Partner price list (scanned)" });
    expect(link.getAttribute("href")).toBe("/reviews/33333333-3333-4333-8333-333333333333");
    expect(screen.getByText("Sales discount policy")).toBeTruthy();
    expect(screen.getByText("Extraction degraded")).toBeTruthy();
  });

  it("marks reviews in the local zone", async () => {
    server.use(http.get("*/api/v1/me", () => HttpResponse.json({ ...people.reader, zone: "local" })));
    server.use(http.get("*/api/v1/reviews", () => HttpResponse.json({ items: [{ ...reviewRows[0], local_only: true }, reviewRows[1]] })));
    renderList("approver");
    expect(await screen.findByText("Confidential – local only")).toBeTruthy();
    expect(screen.getByText("Shared")).toBeTruthy();
  });

  it("shows no marks in the public zone", async () => {
    renderList("approver");
    await screen.findByText("Partner price list (scanned)");
    expect(screen.queryByText("Shared")).toBeNull();
    expect(screen.queryByText("Confidential – local only")).toBeNull();
  });
});
