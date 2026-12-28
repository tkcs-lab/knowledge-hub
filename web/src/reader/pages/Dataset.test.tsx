import "../../shared/theme/jsdomPolyfills";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { http, HttpResponse } from "msw";
import { people, uiConfig } from "../../shared/mocks/hub/session";
import { server } from "../../shared/mocks/server";
import { BrandingProvider } from "../../shared/theme/BrandingProvider";

let Dataset: typeof import("./Dataset").default;
let Datasets: typeof import("./Datasets").default;
beforeAll(async () => {
  server.listen();
  Dataset = (await import("./Dataset")).default;
  Datasets = (await import("./Datasets")).default;
});
afterEach(() => {
  server.resetHandlers();
  server.events.removeAllListeners();
});
afterAll(() => server.close());

function renderAt(path: string) {
  const requests: URL[] = [];
  server.events.on("request:start", ({ request }) => {
    const u = new URL(request.url);
    if (u.pathname.endsWith("/rows")) requests.push(u);
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <BrandingProvider config={uiConfig}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/datasets" element={<Datasets />} />
            <Route path="/datasets/:name" element={<Dataset />} />
          </Routes>
        </MemoryRouter>
      </BrandingProvider>
    </QueryClientProvider>,
  );
  return requests;
}

describe("Dataset", () => {
  it("lists the datasets", async () => {
    renderAt("/datasets");
    expect((await screen.findByRole("link", { name: "Sales pipeline" })).getAttribute("href")).toBe("/datasets/sales_pipeline");
    screen.getByText("Headcount");
  });

  it("shows the rows and sorts on the server", async () => {
    const requests = renderAt("/datasets/sales_pipeline");
    await screen.findByText("Acme renewal");
    fireEvent.click(screen.getByRole("button", { name: "amount" }));
    fireEvent.click(await screen.findByRole("button", { name: "amount ↑" }));
    await waitFor(() => expect(requests.at(-1)?.searchParams.getAll("order")).toEqual(["-amount"]));
    const body = screen.getAllByRole("row")[1];
    expect(within(body).getByText("Acme renewal")).toBeTruthy();
  });

  it("filters by a column value", async () => {
    const requests = renderAt("/datasets/sales_pipeline");
    await screen.findByText("Acme renewal");
    fireEvent.click(screen.getAllByLabelText("Filter column")[0]);
    fireEvent.click(await screen.findByRole("option", { name: "stage", hidden: true }));
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: "won" } });
    await waitFor(() => expect(requests.at(-1)?.searchParams.get("where")).toBe('[{"column":"stage","op":"eq","value":"won"}]'));
    await waitFor(() => expect(screen.queryByText("Globex expansion")).toBeNull());
  });

  it("sends as_of", async () => {
    const requests = renderAt("/datasets/sales_pipeline?as_of=2026-11-30");
    await screen.findByText("Acme renewal");
    expect(requests[0].searchParams.get("as_of")).toBe("2026-11-30");
  });

  it("marks a confidential dataset in the local zone", async () => {
    server.use(http.get("*/api/v1/me", () => HttpResponse.json({ ...people.reader, zone: "local" })));
    renderAt("/datasets/headcount");
    expect(await screen.findByText("Confidential – local only")).toBeTruthy();
  });
});
