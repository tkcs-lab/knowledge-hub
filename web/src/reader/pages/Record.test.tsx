import "../../shared/theme/jsdomPolyfills";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { http, HttpResponse } from "msw";
import { people, uiConfig } from "../../shared/mocks/hub/session";
import { server } from "../../shared/mocks/server";
import { BrandingProvider } from "../../shared/theme/BrandingProvider";

let Record: typeof import("./Record").default;
beforeAll(async () => {
  server.listen();
  Record = (await import("./Record")).default;
});
afterEach(() => {
  server.resetHandlers();
  server.events.removeAllListeners();
});
afterAll(() => server.close());

const asZone = (zone: "public" | "local") =>
  server.use(http.get("*/api/v1/me", () => HttpResponse.json({ ...people.reader, zone })));

function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <BrandingProvider config={uiConfig}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/rec/:uuid" element={<Record />} />
          </Routes>
        </MemoryRouter>
      </BrandingProvider>
    </QueryClientProvider>,
  );
}

describe("Record", () => {
  it("marks a confidential record in the local zone", async () => {
    asZone("local");
    renderAt("/rec/00000000-0000-4000-9000-000000000002");
    await screen.findByText("Onboarding checklist");
    expect(await screen.findByText("Confidential – local only")).toBeTruthy();
  });

  it("shows no mark in the public zone", async () => {
    renderAt("/rec/00000000-0000-4000-9000-000000000002");
    await screen.findByText("Onboarding checklist");
    expect(screen.queryByText("Confidential – local only")).toBeNull();
  });
});
