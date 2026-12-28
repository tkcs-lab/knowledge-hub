import "../../shared/theme/jsdomPolyfills";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { people, uiConfig } from "../../shared/mocks/hub/session";
import { server } from "../../shared/mocks/server";
import { BrandingProvider } from "../../shared/theme/BrandingProvider";

// The hub client captures `fetch` when it is imported, so Home loads after msw patched it.
let Home: typeof import("./Home").default;
beforeAll(async () => {
  server.listen();
  Home = (await import("./Home")).default;
});
afterEach(() => {
  server.resetHandlers();
  localStorage.clear();
});
afterAll(() => server.close());

function renderHome(person: "reader" | "approver") {
  localStorage.setItem("kh-mock-person", person);
  server.use(
    http.get("*/api/v1/reviews", () => HttpResponse.json({ items: [{ revision: "a" }, { revision: "b" }] })),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <BrandingProvider config={uiConfig}>
        <MemoryRouter>
          <Home />
        </MemoryRouter>
      </BrandingProvider>
    </QueryClientProvider>,
  );
}

describe("Home", () => {
  it("shows the welcome text, recently updated and due for review", async () => {
    renderHome("reader");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Corporate knowledge in one place");
    expect(screen.getByText("Find, read and trust what the company knows.")).toBeTruthy();
    expect(await screen.findByText("Document 01 Pricing")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Recently updated" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Due for review" })).toBeTruthy();
  });

  it("marks the listed documents in the local zone and not in the public zone", async () => {
    renderHome("reader");
    await screen.findByText("Document 01 Pricing");
    expect(screen.queryByText("Shared")).toBeNull();
    cleanup();
    server.use(http.get("*/api/v1/me", () => HttpResponse.json({ ...people.reader, zone: "local" })));
    renderHome("reader");
    expect((await screen.findAllByText("Shared")).length).toBeGreaterThan(0);
  });

  it("shows reviews waiting only for an approver", async () => {
    renderHome("approver");
    expect(await screen.findByText("2 reviews waiting")).toBeTruthy();
  });

  it("does not show reviews waiting for a reader", async () => {
    renderHome("reader");
    await screen.findByText("Document 01 Pricing");
    expect(screen.queryByText(/reviews? waiting/)).toBeNull();
  });
});
