import { http, HttpResponse } from "msw";
import type { components } from "../../api/schema";
import { samplePdfBytes } from "../fixtures/sample-pdf";
import { catalogDocuments } from "./catalog";

type DocumentDetail = components["schemas"]["DocumentDetail"];
type RevisionRow = components["schemas"]["RevisionRow"];
type ContentAnswer = components["schemas"]["ContentAnswer"];

/** The ids of hub/catalog.ts that open: a PDF, a Markdown document with three revisions, a superseded one. */
export const pdfDoc = catalogDocuments[16]; // application/pdf, degraded extraction
export const markdownDoc = catalogDocuments[1]; // text/markdown
export const supersededDoc = catalogDocuments[7]; // superseded by pdfDoc
/** A document of a group the mock reader is not in; it answers 404 like an unknown id. */
export const FINANCE_ID = "00000000-0000-4000-8000-0000000000f1";

/** Groups the mock reader can read (the groups of the catalog). */
const readableGroups = ["sales", "hr"];
const finance = { uuid: FINANCE_ID, group: "finance" };

const rendition = {
  id: "99999999-9999-4999-8999-999999999999",
  state: "degraded" as const,
  created_at: "2026-11-20T10:00:00Z",
  accepted_by: "approver@example.com",
  quality: { state: "degraded", reasons: ["partial", "pages_without_text"], metrics: {} },
  versions: { docling: "2.9.0", converter: "kh-convert 1.2.0" },
};

function detail(doc: (typeof catalogDocuments)[number], extra: Partial<DocumentDetail>): DocumentDetail {
  return {
    id: doc.id,
    ai_generated_content: null,
    table_uncertain: null,
    assessment: null,
    assessment_reasons: null,
    recognition: null,
    provisional: null,
    form_uncertain: null,
    findings: null,
    authority: doc.authority,
    state: "published",
    audience: doc.group,
    labels: doc.labels,
    title: doc.title,
    revision: doc.revision ?? 1,
    revision_id: "88888888-8888-4888-8888-888888888888",
    review_by: doc.review_by ?? "",
    stale: doc.stale,
    source: doc.source,
    source_ref: doc.source_ref,
    source_url: doc.source_url ?? "",
    policy: "default",
    submitted_by_type: "claude_client",
    approved_by: "approver@example.com",
    published_at: "2026-11-20T10:00:00Z",
    supersedes: [],
    superseded_by: "",
    derived_from: [],
    content_type: doc.content_type ?? "text/markdown",
    original_sha256: null,
    original_size: null,
    truncated: null,
    rendition: null,
    url: doc.url,
    superseded_by_title: null,
    history_count: 1,
    hub_url: "",
    authority_rank: 2,
    lifecycle: doc.stale ? "stale" : "current",
    updated_at: "2026-11-20T10:00:00Z",
    citation: doc.title,
    local_only: doc.local_only,
    ...extra,
  };
}

export const details: Record<string, DocumentDetail> = {
  [pdfDoc.uuid]: detail(pdfDoc, {
    revision: 1,
    original_sha256: "ab".repeat(32),
    original_size: 1024,
    rendition,
    supersedes: [supersededDoc.id],
  }),
  [markdownDoc.uuid]: detail(markdownDoc, { revision: 3, history_count: 3, content_type: "text/markdown" }),
  [supersededDoc.uuid]: detail(supersededDoc, {
    revision: 1,
    superseded_by: pdfDoc.id,
    superseded_by_title: pdfDoc.title,
    content_type: "text/markdown",
  }),
};

const revisionContents: Record<number, string> = {
  1: "# Handbook\n\nTravel is booked by the employee.\n\nExpenses are paid within 30 days.",
  2: "# Handbook\n\nTravel is booked by the employee.\n\nExpenses are paid within 14 days.\n\nSee the finance page.",
  3: "# Handbook\n\nTravel is booked through the portal.\n\nExpenses are paid within 14 days.\n\nSee the finance page.",
};

function revisionRow(number: number): RevisionRow {
  const published = number === 3;
  return {
    number,
    title: markdownDoc.title,
    authority: "reference",
    published_authority: "reference",
    state: published ? "published" : "retired",
    approved_by: "approver@example.com",
    published_at: `2026-1${number}-01T09:00:00Z`,
    summary: `Revision ${number}`,
    source_revision: null,
    sha256: String(number).repeat(64),
    content_type: "text/markdown",
    size: revisionContents[number].length,
    url: `/doc/${markdownDoc.uuid}/v/${number}`,
  };
}

function notFound() {
  return HttpResponse.json({ error: "not_found", message: "Not found." }, { status: 404 });
}

function lookup(id: unknown): DocumentDetail | null {
  if (typeof id !== "string" || id === finance.uuid) return null;
  if (!readableGroups.includes(catalogDocuments.find((d) => d.uuid === id)?.group ?? "")) return null;
  return details[id] ?? null;
}

function revisionParam(request: Request): number | null {
  const n = new URL(request.url).searchParams.get("revision");
  return n === null ? null : Number(n);
}

export const handlers = [
  http.get("*/api/v1/documents/:id/revisions", ({ params }) => {
    const d = lookup(params.id);
    if (!d) return notFound();
    const numbers = d.history_count === 3 ? [3, 2, 1] : [d.revision];
    const items =
      d.history_count === 3
        ? numbers.map(revisionRow)
        : numbers.map((n) => ({ ...revisionRow(n), title: d.title, state: "published" as const, url: d.url }));
    return HttpResponse.json({ items });
  }),
  http.get("*/api/v1/documents/:id/content", ({ params, request }) => {
    const d = lookup(params.id);
    if (!d) return notFound();
    const rev = revisionParam(request);
    let answer: ContentAnswer;
    if (d.content_type === "application/pdf") {
      answer = {
        format: "markdown",
        body: "# Self-test\n\nThis page has a heading, a sentence and one ruled table.\n",
        truncated: false,
        extraction: "degraded",
        rendition: rendition.id,
      };
    } else {
      answer = {
        format: "markdown",
        body: revisionContents[rev ?? d.revision] ?? "# Document\n\nText.",
        truncated: false,
        extraction: null,
        rendition: null,
      };
    }
    return HttpResponse.json(answer);
  }),
  http.get("*/api/v1/documents/:id/original", ({ params }) => {
    const d = lookup(params.id);
    if (!d) return notFound();
    const bytes = d.content_type === "application/pdf" ? samplePdfBytes() : new TextEncoder().encode(revisionContents[3]);
    return new HttpResponse(bytes as BodyInit, {
      headers: {
        "Content-Type": d.content_type === "application/pdf" ? "application/pdf" : "application/octet-stream",
        "Content-Disposition": 'attachment; filename="document"',
      },
    });
  }),
  http.get("*/api/v1/documents/:id", ({ params }) => {
    const d = lookup(params.id);
    return d ? HttpResponse.json(d) : notFound();
  }),
];
