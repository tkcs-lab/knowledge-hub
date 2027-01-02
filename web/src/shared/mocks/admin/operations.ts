import { http, HttpResponse } from "msw";
import type { components } from "../../api/admin-schema";
import previewableOps from "./previewableOps.json";

type Health = components["schemas"]["HealthAnswer"];
type Pipeline = components["schemas"]["PipelineAnswer"];
type Rendition = components["schemas"]["RenditionRow"];
type DocumentRow = components["schemas"]["AdminDocumentRow"];
type KeyRow = components["schemas"]["KeyRow"];
type OpJob = components["schemas"]["OpJob"];
type OpRequest = components["schemas"]["OpRequest"];

export const health: Health = {
  generated_at: "2026-12-10T08:00:00Z",
  checks: [
    { id: "config", status: "ok", detail: "kh.yaml is valid" },
    { id: "database", status: "ok", detail: "" },
    { id: "migrations", status: "ok", detail: "" },
    { id: "hub", status: "warn", detail: "the hub runs an older kh.yaml than the one on disk" },
    { id: "embeddings", status: "fail", detail: "ollama did not answer" },
  ],
};

export const pipeline: Pipeline = {
  jobs: { queued: 4, running: 1, done: 120, failed_retrying: 1, failed_dead: 1 },
  oldest_queued_age_s: 95,
  stuck_running: 0,
  records_without_chunks: 2,
  failed: [
    { id: 7, kind: "index_document", attempts: 5, dead: true, last_error: "embedding failed", created_at: "2026-12-09T10:00:00Z", run_after: null },
    { id: 8, kind: "index_record", attempts: 1, dead: false, last_error: "timeout", created_at: "2026-12-09T11:00:00Z", run_after: "2026-12-10T09:00:00Z" },
  ],
};

export const documents: DocumentRow[] = [
  {
    id: "doc:11111111-1111-4111-8111-111111111111", audience: "sales", local_only: false, state: "published",
    source: "drive", source_ref: "file-1", source_url: "https://example.test/file-1", title: "Partner price list",
    policy: "drive", authority: "reference", published_revision: 2, latest_revision: 2, revisions: 2, pending: 0,
    renditions: 1, superseded_by: null, updated_at: "2026-12-09T09:00:00Z", withdrawn_at: null, purged_at: null,
  },
  {
    id: "doc:22222222-2222-4222-8222-222222222222", audience: "all", local_only: false, state: "published",
    source: "drive", source_ref: "file-2", source_url: "", title: "Onboarding guide",
    policy: "drive", authority: "reference", published_revision: 1, latest_revision: 1, revisions: 1, pending: 0,
    renditions: 1, superseded_by: null, updated_at: "2026-12-08T09:00:00Z", withdrawn_at: null, purged_at: null,
  },
];

const PREVIEW_DIGEST = "a".repeat(64);
const DIGEST_OPS = ["documents.withdraw", "documents.purge", "dataset.delete", "profile.save", "processing.rederive", "processing.reassess", "processing.reindex"];

export const renditions: Rendition[] = [
  {
    id: "r1", document: "doc:11111111-1111-4111-8111-111111111111", title: "Partner price list (scanned)", group: "sales",
    state: "degraded", content_type: "application/pdf", created_at: "2026-12-09T09:00:00Z", finished_at: "2026-12-09T09:01:00Z",
    reasons: ["pages_without_text"], metrics: { pages: 12 }, diagnostics_errors: [], versions: { docling: "2.1" }, accepted_by: null,
  },
  {
    id: "r2", document: "doc:22222222-2222-4222-8222-222222222222", title: "Broken scan", group: "all",
    state: "failed", content_type: "application/pdf", created_at: "2026-12-09T08:00:00Z", finished_at: "2026-12-09T08:02:00Z",
    reasons: [], metrics: {}, diagnostics_errors: ["convert timed out"], versions: {}, accepted_by: null,
  },
];

export const keys: KeyRow[] = [
  { id: "abcdefghij", name: "n8n sales", group: "sales", tools: ["ingest_record"], policy: "sales-records", created_by: "admin@example.com",
    created_at: "2026-11-01T10:00:00Z", expires_at: null, last_used_at: "2026-12-09T10:00:00Z", revoked_at: null },
  { id: "klmnopqrst", name: "old feed", group: "all", tools: [], policy: null, created_by: "admin@example.com",
    created_at: "2026-10-01T10:00:00Z", expires_at: null, last_used_at: null, revoked_at: "2026-11-15T10:00:00Z" },
];

/** A 32-hex job id, as the real panel answers. */
let counter = 0;
const jobs = new Map<string, { req: OpRequest; polls: number }>();

export function opOutput(req: OpRequest): string {
  if (req.op === "profile.save") return req.dry_run ? JSON.stringify({ digest: PREVIEW_DIGEST }) : "profile saved\n";
  return req.dry_run ? `--- before\n+++ after\n@@ -1 +1 @@\n-old\n+${req.op}\n` : `${req.op}: done\n`;
}

export const handlers = [
  http.get("*/api/health", () => HttpResponse.json(health)),
  http.get("*/api/pipeline", () => HttpResponse.json(pipeline)),
  http.get("*/api/renditions", ({ request }) => {
    const state = new URL(request.url).searchParams.get("state");
    const items = state ? renditions.filter((r) => r.state === state) : renditions;
    return HttpResponse.json({ items, next: null });
  }),
  http.get("*/api/documents", ({ request }) => {
    const state = new URL(request.url).searchParams.get("state") ?? "published";
    return HttpResponse.json({ items: documents.filter((d) => d.state === state), next: null });
  }),
  http.get("*/api/keys", () => HttpResponse.json({ items: keys })),
  http.post("*/api/ops", async ({ request }) => {
    const req = (await request.json()) as OpRequest;
    if (req.dry_run && !previewableOps.includes(req.op)) {
      return HttpResponse.json(
        { error: "bad_args", detail: "dry_run is not available for this operation" },
        { status: 400 },
      );
    }
    const id = (++counter).toString(16).padStart(32, "0");
    jobs.set(id, { req, polls: 0 });
    return HttpResponse.json({ id, state: "running" });
  }),
  http.get("*/api/ops/:id", ({ params }) => {
    const entry = jobs.get(String(params.id));
    if (!entry) return HttpResponse.json({ error: "not_found", detail: "no such operation" }, { status: 404 });
    entry.polls += 1;
    const done = entry.polls >= 2;
    const job: OpJob = {
      id: String(params.id), op: entry.req.op, dry_run: entry.req.dry_run, state: done ? "done" : "running",
      started_at: "2026-12-10T08:00:00Z", finished_at: done ? "2026-12-10T08:00:02Z" : null,
      exit_code: done ? 0 : null, ok: done ? true : null,
      // A membership change is read at startup: the applied (not the dry) run announces the restart.
      restart_expected: entry.req.op === "member.add" && !entry.req.dry_run,
      output: done ? opOutput(entry.req) : "",
      preview_digest: done && entry.req.dry_run && DIGEST_OPS.includes(entry.req.op) ? PREVIEW_DIGEST : null,
    };
    return HttpResponse.json(job);
  }),
];
