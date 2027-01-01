import { http, HttpResponse } from "msw";
import type { components } from "../../api/schema";
import { catalogDocuments } from "./catalog";

type Hit = components["schemas"]["SearchHit"];
type Record_ = components["schemas"]["RecordDetail"];

export const records: Record_[] = [
  {
    id: "rec:00000000-0000-4000-9000-000000000001",
    title: "Pricing call notes",
    body: "Customer asked about <b>pricing</b> tiers & discounts.\nFollow up next week.",
    source: "crm",
    source_ref: "call-1",
    source_url: "",
    audience: "sales",
    authority: "informal",
    labels: ["topic:pricing"],
    note: null,
    occurred_at: "2026-11-20T10:00:00Z",
    outdated: false,
    outdated_at: "",
    replaced_by: null,
    row: "",
    written_by: "sync",
    hub_url: "",
    authority_rank: 1,
    lifecycle: "current",
    citation: "record",
    local_only: false,
  },
  {
    id: "rec:00000000-0000-4000-9000-000000000002",
    title: "Onboarding checklist",
    body: "Day one: laptop, accounts, badge.",
    source: "hr-system",
    source_ref: "ob-2",
    source_url: "https://source.example.com/ob-2",
    audience: "hr",
    authority: "reference",
    labels: ["topic:hr"],
    note: "Imported",
    occurred_at: "2026-11-21T10:00:00Z",
    outdated: false,
    outdated_at: "",
    replaced_by: null,
    row: "",
    written_by: "sync",
    hub_url: "",
    authority_rank: 1,
    lifecycle: "current",
    citation: "record",
    local_only: true,
  },
];

function documentHit(d: (typeof catalogDocuments)[number], i: number): Hit {
  return {
    id: d.id,
    title: d.title,
    snippet: `${d.title} explains the <rules> for ${d.labels[0]}.`,
    authority: d.authority,
    audience: d.group,
    labels: d.labels,
    source: d.source,
    source_url: d.source_url,
    content_type: d.content_type,
    extraction: d.extraction,
    rendition: null,
    revision: d.revision,
    page_from: i % 2 === 0 ? 3 : null,
    page_to: i % 2 === 0 ? 4 : null,
    heading_path: i % 2 === 0 ? ["Rules", "Details"] : [],
    dataset_row: "",
    occurred_at: "",
    outdated: false,
    replaced_by: "",
    score: 1 - i / 100,
    similarity: null,
    stale: d.stale,
    url: d.url,
    hub_url: "",
    authority_rank: 2,
    lifecycle: d.stale ? "stale" : "current",
    published_at: "",
    updated_at: "",
    citation: d.title,
    ai_generated: false,
    table_uncertain: null,
    assessment: null,
    assessment_reasons: null,
    recognition: null,
    provisional: null,
    form_uncertain: null,
    local_only: d.local_only,
  };
}

function recordHit(r: Record_, i: number): Hit {
  return {
    ...documentHit(catalogDocuments[0], i),
    id: r.id,
    title: r.title,
    snippet: r.body.slice(0, 80),
    authority: r.authority,
    audience: r.audience,
    labels: r.labels,
    source: r.source,
    content_type: null,
    extraction: null,
    revision: null,
    page_from: null,
    page_to: null,
    heading_path: [],
    url: `/rec/${r.id.slice(4)}`,
    local_only: r.local_only,
  };
}

export function searchAnswer(params: URLSearchParams): components["schemas"]["SearchAnswer"] {
  const q = (params.get("q") ?? "").toLowerCase();
  const min = params.get("min_authority");
  const rank: Record<string, number> = { authoritative: 3, reference: 2, informal: 1 };
  const authority = params.getAll("authority");
  const labels = params.getAll("labels");
  const all: Hit[] = [
    ...catalogDocuments.filter((d) => d.superseded_by === null).map(documentHit),
    ...records.map(recordHit),
  ];
  const hits = all
    .filter((h) => h.title.toLowerCase().includes(q) || h.snippet.toLowerCase().includes(q))
    .filter((h) => !min || (rank[h.authority] ?? 0) >= (rank[min] ?? 0))
    .filter((h) => authority.length === 0 || authority.includes(h.authority))
    .filter((h) => labels.every((l) => h.labels.includes(l)))
    .slice(0, Math.min(50, Number(params.get("limit") ?? 10)));
  return { mode: q.includes("offline") ? "keyword" : "hybrid", hits, next_cursor: null };
}

export const handlers = [
  http.get("*/api/v1/search", ({ request }) => HttpResponse.json(searchAnswer(new URL(request.url).searchParams))),
  http.get("*/api/v1/records/:id", ({ params }) => {
    const found = records.find((r) => r.id === `rec:${params.id}`);
    return found
      ? HttpResponse.json(found)
      : HttpResponse.json({ error: "not_found", message: "Not found." }, { status: 404 });
  }),
];
