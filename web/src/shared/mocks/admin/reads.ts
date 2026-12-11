import { http, HttpResponse } from "msw";
import type { components } from "../../api/admin-schema";

type Authority = components["schemas"]["AuthorityRow"];
type Policies = components["schemas"]["PolicyList"];
type AuditRow = components["schemas"]["AuditRow"];
type Usage = components["schemas"]["UsageAnswer"];

export const authority: Authority[] = [
  { name: "canonical", rank: 1, weight: 1.0, description: "Approved company documents" },
  { name: "operational", rank: 2, weight: 0.7, description: "Records from operating systems" },
  { name: "informal", rank: 3, weight: 0.4, description: null },
];

export const policies: Policies = {
  applied_digest: "a".repeat(64),
  applied_at: "2026-12-09T10:00:00Z",
  config_digest: "b".repeat(64),
  in_sync: false,
  policies: [
    {
      name: "sales-records", audience: "sales", kind: "record", sources: ["n8n"], scope: ["sales"], content_types: [],
      authority: "operational", max_authority: "operational", labels: [], operations: ["ingest_record"], publish: "auto",
      on_update: null, reduced_authority: null, on_source_delete: "withdraw", approver_group: "sales-leads",
    },
    {
      name: "handbook", audience: "all", kind: "document", sources: ["drive"], scope: ["all"], content_types: ["application/pdf"],
      authority: "canonical", max_authority: "canonical", labels: [], operations: ["propose_doc"], publish: "approval",
      on_update: "review", reduced_authority: "informal", on_source_delete: "keep", approver_group: "admins",
    },
  ],
};

/** 120 events with ids 120..1, newest first, 50 per page; `next` is the id of the last item of the page. */
export const auditEvents: AuditRow[] = Array.from({ length: 120 }, (_, i) => {
  const id = 120 - i;
  const action = id % 3 === 0 ? "admin_op" : id % 3 === 1 ? "signed_in" : "published";
  return {
    id, at: new Date(Date.UTC(2026, 11, 10, 8, 0, 0) - i * 60_000).toISOString(), actor_sub: `u:person${id % 4}@example.com`,
    actor_type: "admin", action, target: action === "published" ? `doc:${String(id).padStart(8, "0")}-1111-4111-8111-111111111111` : "u:x",
    policy: null, detail: action === "admin_op" ? { args: ["doc"], dry_run: true, exit_code: 0 } : {},
  };
});

export const usage: Usage = {
  days: [
    { day: "2026-12-10", searches: 12, opens: 30, people: 5 },
    { day: "2026-12-09", searches: 8, opens: 21, people: 4 },
  ],
  top_documents: [
    { id: "doc:11111111-1111-4111-8111-111111111111", title: "Partner price list", opens: 14 },
    { id: "doc:22222222-2222-4222-8222-222222222222", title: null, opens: 9 },
  ],
};

export const handlers = [
  http.get("*/api/authority", () => HttpResponse.json({ authority })),
  http.get("*/api/policies", () => HttpResponse.json(policies)),
  http.get("*/api/audit", ({ request }) => {
    const q = new URL(request.url).searchParams;
    const limit = Number(q.get("limit") ?? 50);
    const before = q.get("before");
    let rows = auditEvents;
    const action = q.get("action");
    const target = q.get("target");
    const since = q.get("since");
    if (action) rows = rows.filter((r) => r.action === action);
    if (target) rows = rows.filter((r) => r.target?.includes(target));
    if (since) rows = rows.filter((r) => r.at >= since);
    if (before) rows = rows.filter((r) => r.id < Number(before));
    const items = rows.slice(0, limit);
    const more = rows.length > limit;
    return HttpResponse.json({ items, next: more ? String(items[items.length - 1].id) : null });
  }),
  http.get("*/api/usage", () => HttpResponse.json(usage)),
];
