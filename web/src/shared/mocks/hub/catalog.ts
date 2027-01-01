import { http, HttpResponse } from "msw";
import type { components } from "../../api/schema";

type DocumentRow = components["schemas"]["DocumentRow"];
type Facets = components["schemas"]["FacetsAnswer"];

const authorities = [
  { name: "authoritative", rank: 3 },
  { name: "reference", rank: 2 },
  { name: "informal", rank: 1 },
];
const groups = ["sales", "hr"];
const labelSets: string[][] = [
  ["product:ember", "region:emea"],
  ["product:flint", "region:apac"],
  ["topic:pricing", "product:ember"],
  ["topic:hr", "region:emea"],
  ["topic:hr", "region:apac"],
  ["product:flint", "topic:pricing"],
];
const day = 86_400_000;
const now = Date.UTC(2026, 11, 1);

function makeDocument(i: number): DocumentRow {
  const uuid = `00000000-0000-4000-8000-${String(i + 1).padStart(12, "0")}`;
  const group = i % 5 === 0 ? "hr" : groups[i % 2];
  const superseded = i === 7 || i === 8;
  const stale = i === 3 || i === 11 || i === 19;
  return {
    id: `doc:${uuid}`,
    uuid,
    title: `Document ${String(i + 1).padStart(2, "0")} ${["Pricing", "Onboarding", "Travel", "Security"][i % 4]}`,
    group,
    labels: labelSets[i % labelSets.length],
    // 3 authoritative, 2 reference, 1 informal in every block of 6
    authority: authorities[i % 6 < 3 ? 0 : i % 6 < 5 ? 1 : 2].name,
    state: "published",
    stale,
    review_by: stale ? new Date(now - (30 - i) * day).toISOString().slice(0, 10) : i % 4 === 0 ? new Date(now + (i + 10) * day).toISOString().slice(0, 10) : null,
    source: i % 3 === 0 ? "drive" : "wiki",
    source_ref: `ref-${i + 1}`,
    source_url: i % 2 === 0 ? `https://source.example.com/${i + 1}` : "",
    content_type: i % 2 === 0 ? "application/pdf" : "text/markdown",
    extraction: i % 2 === 0 ? (i % 8 === 0 ? "degraded" : "passed") : null,
    revision: 1 + (i % 3),
    updated_at: new Date(now - i * day).toISOString(),
    superseded_by: superseded ? `doc:00000000-0000-4000-8000-${String(i + 10).padStart(12, "0")}` : null,
    url: `/doc/${uuid}`,
    local_only: group === "hr",
    assessment: null,
    assessment_reasons: null,
    recognition: null,
    provisional: null,
  };
}

export const catalogDocuments: DocumentRow[] = Array.from({ length: 60 }, (_, i) => makeDocument(i));

function readableCount<T>(rows: DocumentRow[], key: (d: DocumentRow) => T[]): Map<T, number> {
  const counts = new Map<T, number>();
  for (const d of rows) for (const k of key(d)) counts.set(k, (counts.get(k) ?? 0) + 1);
  return counts;
}

export function facetsAnswer(): Facets {
  const rows = catalogDocuments.filter((d) => d.superseded_by === null);
  const byLabel = readableCount(rows, (d) => d.labels);
  const facet = (prefix: string, title: string) => ({
    prefix,
    title,
    values: [...byLabel.entries()]
      .filter(([l]) => l.startsWith(prefix))
      .map(([l, count]) => ({ label: l.slice(prefix.length), count })),
  });
  return {
    facets: [facet("product:", "Products"), facet("region:", "Regions"), facet("topic:", "Topics")],
    sources: [...readableCount(rows, (d) => [d.source]).entries()].map(([source, count]) => ({ source, count })),
    groups: [...readableCount(rows, (d) => [d.group]).entries()].map(([group, count]) => ({ group, count })),
    authority: authorities.map((a) => ({ ...a, count: rows.filter((d) => d.authority === a.name).length })),
  };
}

type Sort = "updated_desc" | "updated_asc" | "title_asc" | "title_desc" | "review_by_asc";

const compare: Record<Sort, (a: DocumentRow, b: DocumentRow) => number> = {
  updated_desc: (a, b) => b.updated_at.localeCompare(a.updated_at) || a.uuid.localeCompare(b.uuid),
  updated_asc: (a, b) => a.updated_at.localeCompare(b.updated_at) || a.uuid.localeCompare(b.uuid),
  title_asc: (a, b) => a.title.toLowerCase().localeCompare(b.title.toLowerCase()) || a.uuid.localeCompare(b.uuid),
  title_desc: (a, b) => b.title.toLowerCase().localeCompare(a.title.toLowerCase()) || a.uuid.localeCompare(b.uuid),
  review_by_asc: (a, b) => (a.review_by ?? "9999").localeCompare(b.review_by ?? "9999") || a.uuid.localeCompare(b.uuid),
};

/** Every filter of 3.7, applied in memory. */
export function listDocuments(params: URLSearchParams): { items: DocumentRow[]; next_cursor: string | null } {
  const labels = params.getAll("labels");
  const prefix = params.get("prefix");
  const label = params.get("label");
  const authority = params.getAll("authority");
  const source = params.get("source");
  const group = params.get("group");
  const stale = params.get("stale");
  const includeSuperseded = params.get("include_superseded") === "true";
  const after = params.get("updated_after");
  const before = params.get("updated_before");
  const q = params.get("q_title")?.toLowerCase();
  const sort = (params.get("sort") ?? "updated_desc") as Sort;
  const limit = Math.min(100, Math.max(1, Number(params.get("limit") ?? 50)));
  const offset = params.get("cursor") ? Number(atob(params.get("cursor") as string)) : 0;

  const rows = catalogDocuments
    .filter((d) => includeSuperseded || d.superseded_by === null)
    .filter((d) => labels.every((l) => d.labels.includes(l)))
    .filter((d) => (prefix && label ? d.labels.includes(prefix + label) : true))
    .filter((d) => (prefix && !label ? d.labels.some((l) => l.startsWith(prefix)) : true))
    .filter((d) => authority.length === 0 || authority.includes(d.authority))
    .filter((d) => !source || d.source === source)
    .filter((d) => !group || d.group === group)
    .filter((d) => (stale === "true" ? d.stale : true))
    .filter((d) => !after || d.updated_at.slice(0, 10) >= after)
    .filter((d) => !before || d.updated_at.slice(0, 10) <= before)
    .filter((d) => !q || d.title.toLowerCase().includes(q) || d.source_ref.toLowerCase().includes(q))
    .sort(compare[sort] ?? compare.updated_desc);

  const items = rows.slice(offset, offset + limit);
  const end = offset + limit;
  return { items, next_cursor: end < rows.length ? btoa(String(end)) : null };
}

export const handlers = [
  http.get("*/api/v1/facets", () => HttpResponse.json(facetsAnswer())),
  http.get("*/api/v1/documents", ({ request }) => HttpResponse.json(listDocuments(new URL(request.url).searchParams))),
];
