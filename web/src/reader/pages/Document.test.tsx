import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "../../shared/api/client";
import { http, HttpResponse } from "msw";
import { people } from "../../shared/mocks/hub/session";
import { details, FINANCE_ID, markdownDoc, pdfDoc, supersededDoc } from "../../shared/mocks/hub/document";
import { server } from "../../shared/mocks/server";
import Document from "./Document";

await vi.hoisted(async () => {
  const { server } = await import("../../shared/mocks/server");
  server.listen();
});

afterEach(() => {
  server.resetHandlers();
  queryClient.clear();
});
afterAll(() => server.close());

function renderAt(path: string) {
  return render(
    <MantineProvider>
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/doc/:uuid" element={<Document />} />
            <Route path="/doc/:uuid/v/:number" element={<Document />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  );
}

describe("Document", () => {
  it("Link opened by a non-member", async () => {
    renderAt(`/doc/${FINANCE_ID}`);
    expect(await screen.findByText("This document does not exist or you cannot open it.")).toBeTruthy();
    expect(screen.queryByRole("tab", { name: "Preview" })).toBeNull();
  });

  it("Reader sees a doubt: the assessment, its reasons and the pages with links to the original", async () => {
    server.use(
      http.get("*/api/v1/documents/:id", () =>
        HttpResponse.json({
          ...details[markdownDoc.uuid],
          assessment: "uncertain",
          assessment_reasons: ["incomplete_checks"],
          provisional: true,
          findings: [{ check: "table_header", reason: "no_header", page: 3, box: null }],
        }),
      ),
    );
    renderAt(`/doc/${markdownDoc.uuid}`);
    expect(await screen.findByText("Uncertain")).toBeTruthy();
    expect(screen.getByText("some checks could not run")).toBeTruthy();
    expect(screen.getByRole("link", { name: "page 3" }).getAttribute("href")).toBe(`/doc/${markdownDoc.uuid}#page=3`);
    expect(screen.getByText("Provisional: the second reading that the policy asks for is not accepted yet")).toBeTruthy();
  });

  it("says a clear text was only checked, and shows nothing for an item without assessment", async () => {
    server.use(
      http.get("*/api/v1/documents/:id", () => HttpResponse.json({ ...details[markdownDoc.uuid], assessment: "clear", assessment_reasons: [] })),
    );
    const first = renderAt(`/doc/${markdownDoc.uuid}`);
    expect(await screen.findByText("No problem found by the checks")).toBeTruthy();
    expect(screen.getByText("The checks found nothing. No person has verified this text.")).toBeTruthy();
    first.unmount();
    queryClient.clear();
    server.use(http.get("*/api/v1/documents/:id", () => HttpResponse.json({ ...details[markdownDoc.uuid], assessment: null })));
    renderAt(`/doc/${markdownDoc.uuid}`);
    await screen.findByText("Document text");
    expect(screen.queryByLabelText("Assessment")).toBeNull();
  });

  it("shows the AI badge from ai_generated_content only", async () => {
    server.use(
      http.get("*/api/v1/documents/:id", () => HttpResponse.json({ ...details[markdownDoc.uuid], ai_generated_content: true })),
        );
    renderAt(`/doc/${markdownDoc.uuid}`);
    expect(await screen.findByText("AI-generated, unverified")).toBeTruthy();
  });

  it("shows the table line for true only", async () => {
    const line = "Table headings or checkboxes not confirmed: check the original";
    server.use(http.get("*/api/v1/documents/:id", () => HttpResponse.json({ ...details[markdownDoc.uuid], table_uncertain: true })));
    const first = renderAt(`/doc/${markdownDoc.uuid}`);
    expect(await screen.findByText(line)).toBeTruthy();
    first.unmount();
    for (const flag of [false, null]) {
      queryClient.clear();
      server.use(http.get("*/api/v1/documents/:id", () => HttpResponse.json({ ...details[markdownDoc.uuid], table_uncertain: flag })));
      const r = renderAt(`/doc/${markdownDoc.uuid}`);
      await screen.findByText("Document text");
      expect(screen.queryByText(line)).toBeNull();
      r.unmount();
    }
  });

  it("shows no AI badge without the flag", async () => {
    renderAt(`/doc/${markdownDoc.uuid}`);
    await screen.findByText("Document text");
    expect(screen.queryByText("AI-generated, unverified")).toBeNull();
  });

  it("an unknown id answers the same text", async () => {
    renderAt("/doc/00000000-0000-4000-8000-ffffffffffff");
    expect(await screen.findByText("This document does not exist or you cannot open it.")).toBeTruthy();
  });

  it("labels the PDF preview Original and shows the degraded notice", async () => {
    renderAt(`/doc/${pdfDoc.uuid}#page=2`);
    expect(await screen.findByText("Original")).toBeTruthy();
    expect(
      await screen.findByText(
        "Extraction is incomplete: some pages could not be converted, some pages have no text (scanned without OCR)",
      ),
    ).toBeTruthy();
  });

  it("shows authored Markdown as Document text and lists every detail", async () => {
    renderAt(`/doc/${markdownDoc.uuid}`);
    expect(await screen.findByText("Document text")).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Handbook" })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Details" }));
    expect(await screen.findByText("history_count")).toBeTruthy();
    expect(screen.getByText("original_sha256")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Copy link" })).toBeTruthy();
    expect(screen.getByText("Download original")).toBeTruthy();
  });

  it("links a superseded document to its successor", async () => {
    renderAt(`/doc/${supersededDoc.uuid}`);
    const link = await screen.findByRole("link", { name: pdfDoc.title });
    expect(link.getAttribute("href")).toBe(`/doc/${pdfDoc.uuid}`);
  });

  it("shows the processing tab in words", async () => {
    renderAt(`/doc/${pdfDoc.uuid}`);
    fireEvent.click(await screen.findByRole("tab", { name: "Processing" }));
    expect(await screen.findByText("some pages have no text (scanned without OCR)")).toBeTruthy();
    expect(screen.getByText("2.9.0")).toBeTruthy();
  });

  describe("Stored text tab", () => {
    const answer = (body: object, status = 200) =>
      server.use(http.get("*/api/v1/documents/:id/content", () => HttpResponse.json(body, { status })));
    const openTab = async (path: string) => {
      renderAt(path);
      fireEvent.click(await screen.findByRole("tab", { name: "Stored text" }));
    };
    const source = () => screen.findByRole("region", { name: "Stored text" });

    it("shows the extracted Markdown of a PDF as source, then formatted", async () => {
      await openTab(`/doc/${pdfDoc.uuid}`);
      expect((await source()).textContent).toContain("# Self-test");
      expect(screen.getByText("Stored Markdown")).toBeTruthy();
      expect(screen.getByText("Extraction degraded")).toBeTruthy();
      fireEvent.click(screen.getByRole("switch", { name: "Show formatted" }));
      expect(await screen.findByRole("heading", { name: "Self-test" })).toBeTruthy();
      expect(screen.queryByRole("region", { name: "Stored text" })).toBeNull();
    });

    it("shows the text of the revision in the address", async () => {
      await openTab(`/doc/${markdownDoc.uuid}/v/1`);
      expect((await source()).textContent).toContain("Expenses are paid within 30 days.");
      expect(screen.queryByText(/^Extraction /)).toBeNull();
    });

    it("shows markup as text and marks model text and a cut", async () => {
      const body = "<script>alert(1)</script>";
      server.use(
        http.get("*/api/v1/documents/:id", () => HttpResponse.json({ ...details[pdfDoc.uuid], ai_generated_content: true })),
      );
      answer({ format: "markdown", body, truncated: true, extraction: "passed", rendition: null });
      await openTab(`/doc/${pdfDoc.uuid}`);
      const region = await source();
      expect(region.textContent).toBe(body);
      expect(region.querySelector("script")).toBeNull();
      expect(screen.getByText("AI-generated, unverified")).toBeTruthy();
      expect(screen.getByText("The text is cut here.")).toBeTruthy();
    });

    it("offers no formatted view of plain text", async () => {
      answer({ format: "text", body: "plain", truncated: false, extraction: null, rendition: null });
      await openTab(`/doc/${markdownDoc.uuid}`);
      await source();
      expect(screen.getByText("Stored plain text")).toBeTruthy();
      expect(screen.queryByRole("switch")).toBeNull();
    });

    it("says so when the document has no stored text", async () => {
      answer({ error: "not_found", message: "Not found." }, 404);
      await openTab(`/doc/${pdfDoc.uuid}`);
      expect(await screen.findByText("No stored text is available for this revision.")).toBeTruthy();
    });

    it("says so when the text cannot be loaded", async () => {
      answer({ error: "internal", message: "Failed." }, 500);
      await openTab(`/doc/${pdfDoc.uuid}`);
      expect(await screen.findByText("The text could not be loaded.", undefined, { timeout: 5000 })).toBeTruthy();
    });
  });

  it("marks the document as confidential in the local zone and keeps local_only out of Details", async () => {
    server.use(http.get("*/api/v1/me", () => HttpResponse.json({ ...people.reader, zone: "local" })));
    server.use(http.get("*/api/v1/documents/:id", () => HttpResponse.json({ ...details[markdownDoc.uuid], local_only: true })));
    renderAt(`/doc/${markdownDoc.uuid}`);
    expect(await screen.findByText("Confidential – local only")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Details" }));
    expect(screen.queryByText("local_only")).toBeNull();
  });

  it("shows no confidentiality mark in the public zone", async () => {
    server.use(http.get("*/api/v1/documents/:id", () => HttpResponse.json({ ...details[markdownDoc.uuid], local_only: true })));
    renderAt(`/doc/${markdownDoc.uuid}`);
    await screen.findByText("Document text");
    expect(screen.queryByText("Confidential – local only")).toBeNull();
  });
});
