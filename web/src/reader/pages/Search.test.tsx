import "../../shared/theme/jsdomPolyfills";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { people, uiConfig } from "../../shared/mocks/hub/session";
import { searchAnswer } from "../../shared/mocks/hub/search";
import { server } from "../../shared/mocks/server";
import { BrandingProvider } from "../../shared/theme/BrandingProvider";

let Search: typeof import("./Search").default;
beforeAll(async () => {
  server.listen();
  Search = (await import("./Search")).default;
});
afterEach(() => {
  server.resetHandlers();
  server.events.removeAllListeners();
});
afterAll(() => server.close());

function renderSearch(path: string) {
  const requests: URL[] = [];
  server.events.on("request:start", ({ request }) => requests.push(new URL(request.url)));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <BrandingProvider config={uiConfig}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/search" element={<Search />} />
          </Routes>
        </MemoryRouter>
      </BrandingProvider>
    </QueryClientProvider>,
  );
  return requests;
}

describe("Search", () => {
  it("shows hits with a page link and no notice in hybrid mode", async () => {
    renderSearch("/search?q=pricing");
    const link = await screen.findByRole("link", { name: "Document 01 Pricing" });
    expect(link.getAttribute("href")).toBe("/doc/00000000-0000-4000-8000-000000000001#page=3");
    expect(screen.queryByText(/Keyword search only/)).toBeNull();
  });

  it("shows the keyword notice when the mode is keyword", async () => {
    renderSearch("/search?q=offline");
    await screen.findByText("Keyword search only: meaning search is unavailable right now.");
  });

  it("shows the AI badge on a hit with ai_generated only", async () => {
    server.use(
      http.get("*/api/v1/search", ({ request }) => {
        const answer = searchAnswer(new URL(request.url).searchParams);
        answer.hits = answer.hits.slice(0, 2).map((h, i) => ({ ...h, ai_generated: i === 0, snippet: "AI-generated: not a flag" }));
        return HttpResponse.json(answer);
      }),
    );
    renderSearch("/search?q=pricing");
    await screen.findAllByRole("article");
    expect(await screen.findAllByText("AI-generated, unverified")).toHaveLength(1);
  });

  it("escapes the snippet text", async () => {
    renderSearch("/search?q=rules");
    await screen.findByRole("link", { name: "Document 01 Pricing" });
    expect(document.body.textContent).toContain("explains the <rules> for");
    expect(document.querySelector("rules")).toBeNull();
  });

  it("shows the table line only when table_uncertain is true and decodes the snippet", async () => {
    const line = "Table headings or checkboxes not confirmed: check the original";
    const hitsWith = (flag: boolean | null) =>
      server.use(
        http.get("*/api/v1/search", ({ request }) => {
          const answer = searchAnswer(new URL(request.url).searchParams);
          answer.hits = answer.hits.slice(0, 1).map((h) => ({ ...h, table_uncertain: flag, snippet: "| a &#124; b | &lt;LOQ |" }));
          return HttpResponse.json(answer);
        }),
      );
    hitsWith(true);
    renderSearch("/search?q=pricing");
    await screen.findByText(line);
    expect(document.body.textContent).toContain("| a | b | <LOQ |");
    expect(document.body.textContent).not.toContain("&lt;");
    expect(document.querySelector("article [style*=\"pre-wrap\"]")).not.toBeNull();
  });

  it.each([false, null])("shows no table line when table_uncertain is %s", async (flag) => {
    server.use(
      http.get("*/api/v1/search", ({ request }) => {
        const answer = searchAnswer(new URL(request.url).searchParams);
        answer.hits = answer.hits.slice(0, 1).map((h) => ({ ...h, table_uncertain: flag }));
        return HttpResponse.json(answer);
      }),
    );
    renderSearch("/search?q=pricing");
    await screen.findAllByRole("article");
    expect(screen.queryByText(/not confirmed/)).toBeNull();
  });

  it("Reader sees a doubt: the mark is on a hit whose passage has one, and on no other", async () => {
    server.use(
      http.get("*/api/v1/search", ({ request }) => {
        const answer = searchAnswer(new URL(request.url).searchParams);
        answer.hits = answer.hits.slice(0, 2).map((h, i) =>
          i === 0
            ? { ...h, assessment: "uncertain" as const, assessment_reasons: ["header_unknown"], provisional: true }
            : { ...h, assessment: "clear" as const, assessment_reasons: [], provisional: false },
        );
        return HttpResponse.json(answer);
      }),
    );
    renderSearch("/search?q=pricing");
    const articles = await screen.findAllByRole("article");
    expect(articles).toHaveLength(2);
    expect(articles[0]!.textContent).toContain("Uncertain");
    expect(articles[0]!.textContent).toContain("the table has no recognized column headings");
    expect(articles[0]!.textContent).toContain("Provisional");
    expect(articles[1]!.textContent).not.toContain("No problem found by the checks");
    expect(articles[1]!.textContent).not.toContain("Uncertain");
  });

  it("marks a failed assessment and shows reason text as text", async () => {
    server.use(
      http.get("*/api/v1/search", ({ request }) => {
        const answer = searchAnswer(new URL(request.url).searchParams);
        answer.hits = answer.hits.slice(0, 1).map((h) => ({ ...h, assessment: "failed" as const, assessment_reasons: ["<b>x</b>"] }));
        return HttpResponse.json(answer);
      }),
    );
    renderSearch("/search?q=pricing");
    const article = (await screen.findAllByRole("article"))[0]!;
    expect(article.textContent).toContain("Failed");
    expect(article.querySelector("b")).toBeNull();
  });

  it("the preset Find a document calls the documents list with q_title", async () => {
    const requests = renderSearch("/search?q=Pricing&preset=Find%20a%20document");
    await screen.findByRole("link", { name: "Document 01 Pricing" });
    expect(requests.some((u) => u.pathname === "/api/v1/documents" && u.searchParams.get("q_title") === "Pricing")).toBe(true);
    expect(requests.some((u) => u.pathname === "/api/v1/search")).toBe(false);
  });

  it("Authoritative only sets min_authority to the top category", async () => {
    const requests = renderSearch("/search?q=document&preset=Authoritative%20only");
    await waitFor(() =>
      expect(requests.some((u) => u.pathname === "/api/v1/search" && u.searchParams.get("min_authority") === "authoritative")).toBe(true),
    );
  });

  it("the history switch sets include_outdated", async () => {
    const requests = renderSearch("/search?q=pricing");
    await screen.findByRole("link", { name: "Document 01 Pricing" });
    fireEvent.click(screen.getByRole("switch", { name: "Include history" }));
    await waitFor(() =>
      expect(requests.some((u) => u.pathname === "/api/v1/search" && u.searchParams.get("include_outdated") === "true")).toBe(true),
    );
  });

  it("marks hits as confidential in the local zone only", async () => {
    server.use(http.get("*/api/v1/me", () => HttpResponse.json({ ...people.reader, zone: "local" })));
    renderSearch("/search?q=onboarding");
    await screen.findByText("Onboarding checklist");
    expect((await screen.findAllByText("Confidential – local only")).length).toBeGreaterThan(0);
  });

  it("shows no confidentiality marks in the public zone", async () => {
    renderSearch("/search?q=onboarding");
    await screen.findByText("Onboarding checklist");
    expect(screen.queryByText("Confidential – local only")).toBeNull();
    expect(screen.queryByText("Shared")).toBeNull();
  });
});
