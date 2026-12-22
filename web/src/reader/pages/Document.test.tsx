import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import { queryClient } from "../../shared/api/client";
import { http, HttpResponse } from "msw";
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

  it("shows the AI badge from ai_generated_content only", async () => {
    server.use(
      http.get("*/api/v1/documents/:id", () => HttpResponse.json({ ...details[markdownDoc.uuid], ai_generated_content: true })),
        );
    renderAt(`/doc/${markdownDoc.uuid}`);
    expect(await screen.findByText("AI-generated, unverified")).toBeTruthy();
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
});
