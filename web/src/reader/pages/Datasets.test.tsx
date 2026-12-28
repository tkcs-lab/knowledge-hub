import "../../shared/theme/jsdomPolyfills";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { http, HttpResponse } from "msw";
import { people, uiConfig } from "../../shared/mocks/hub/session";
import { server } from "../../shared/mocks/server";
import { BrandingProvider } from "../../shared/theme/BrandingProvider";

let Datasets: typeof import("./Datasets").default;
beforeAll(async () => {
  server.listen();
  Datasets = (await import("./Datasets")).default;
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
            <Route path="/datasets" element={<Datasets />} />
          </Routes>
        </MemoryRouter>
      </BrandingProvider>
    </QueryClientProvider>,
  );
}

describe("Datasets", () => {
  it("marks each dataset in the local zone", async () => {
    asZone("local");
    renderAt("/datasets");
    await screen.findByRole("link", { name: "Headcount" });
    expect((await screen.findAllByText("Confidential – local only")).length).toBe(1);
    expect(screen.getAllByText("Shared").length).toBe(1);
  });

  it("shows no marks in the public zone", async () => {
    renderAt("/datasets");
    await screen.findByRole("link", { name: "Headcount" });
    expect(screen.queryByText("Confidential – local only")).toBeNull();
  });
});
