import "../../shared/theme/jsdomPolyfills";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { people } from "../../shared/mocks/hub/session";
import { server } from "../../shared/mocks/server";
import { uiConfig } from "../../shared/mocks/hub/session";
import { BrandingProvider } from "../../shared/theme/BrandingProvider";

// The hub client captures `fetch` when it is imported, so Library loads after msw patched it.
let Library: typeof import("./Library").default;
beforeAll(async () => {
  server.listen();
  Library = (await import("./Library")).default;
});
afterEach(() => {
  server.resetHandlers();
  server.events.removeAllListeners();
});
afterAll(() => server.close());

const asZone = (zone: "public" | "local") =>
  server.use(http.get("*/api/v1/me", () => HttpResponse.json({ ...people.reader, zone })));

function renderLibrary(path = "/library") {
  const requests: URL[] = [];
  server.events.on("request:start", ({ request }) => {
    const url = new URL(request.url);
    if (url.pathname === "/api/v1/documents") requests.push(url);
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <BrandingProvider config={uiConfig}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/library/*" element={<Library />} />
          </Routes>
        </MemoryRouter>
      </BrandingProvider>
    </QueryClientProvider>,
  );
  return requests;
}

describe("Library", () => {
  it("hides superseded documents by default and shows them with the switch", async () => {
    const requests = renderLibrary();
    await screen.findByText("Document 01 Pricing");
    expect(screen.queryByText("Document 08 Security")).toBeNull();
    expect(requests[0].searchParams.get("include_superseded")).toBeNull();
    click(screen.getByLabelText("Include superseded"));
    await waitFor(() => expect(requests.at(-1)?.searchParams.get("include_superseded")).toBe("true"));
    await screen.findByText("Document 08 Security");
  });

  it("filters by the facet value of the route and has no facet panel of its own", async () => {
    const requests = renderLibrary("/library/topic:/hr");
    await screen.findByRole("heading", { level: 1, name: "topic:hr" });
    expect(screen.queryByRole("navigation", { name: "Library facets" })).toBeNull();
    await waitFor(() => {
      const q = requests.at(-1)?.searchParams;
      expect(q?.get("prefix")).toBe("topic:");
      expect(q?.get("label")).toBe("hr");
    });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("topic:hr");
  });

  it("changes the request when the sort changes", async () => {
    const requests = renderLibrary();
    await screen.findByText("Document 01 Pricing");
    expect(requests[0].searchParams.get("sort")).toBe("updated_desc");
    click(screen.getByRole("button", { name: /^Sort:/ }));
    click(await screen.findByRole("menuitem", { name: "Title, A to Z" }));
    await waitFor(() => expect(requests.at(-1)?.searchParams.get("sort")).toBe("title_asc"));
  });

  it("Both kinds in one library: marks every row on the local instance", async () => {
    asZone("local");
    renderLibrary();
    await screen.findByText("Document 01 Pricing");
    expect(await screen.findByRole("columnheader", { name: "Confidentiality" })).toBeTruthy();
    expect((await screen.findAllByText("Confidential – local only")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Shared").length).toBeGreaterThan(0);
  });

  it("Filter by confidentiality: the request carries the parameter", async () => {
    asZone("local");
    Element.prototype.scrollIntoView = () => undefined;
    const requests = renderLibrary();
    const select = await screen.findByRole("combobox", { name: "Confidentiality" });
    click(select);
    click(await screen.findByRole("option", { name: "Confidential – local only", hidden: true }));
    await waitFor(() => expect(requests.at(-1)?.searchParams.get("confidentiality")).toBe("local_only"));
  });

  it("Public instance shows no marks, no column, no filter and sends no parameter", async () => {
    const requests = renderLibrary("/library?confidentiality=local_only");
    await screen.findByText("Document 01 Pricing");
    expect(screen.queryByRole("textbox", { name: "Confidentiality" })).toBeNull();
    expect(screen.queryByRole("columnheader", { name: "Confidentiality" })).toBeNull();
    expect(screen.queryByText("Confidential – local only")).toBeNull();
    expect(screen.queryByText("Shared")).toBeNull();
    expect(requests.every((r) => r.searchParams.get("confidentiality") === null)).toBe(true);
  });

  it("parses the source route", async () => {
    const requests = renderLibrary("/library/source/drive");
    await screen.findByRole("heading", { level: 1, name: "drive" });
    await waitFor(() => expect(requests[0].searchParams.get("source")).toBe("drive"));
  });
});

const click = (el: Element) => fireEvent.click(el);
