import { http, HttpResponse } from "msw";
import type { components } from "../../api/admin-schema";

type Profiles = components["schemas"]["ProfileList"];
type Queue = components["schemas"]["QueueAnswer"];
type Stages = components["schemas"]["DocumentStages"];

export const profiles: Profiles = {
  catalog_updated_at: "2026-12-10T07:00:00Z",
  catalog: {
    versions: { docling: "2.159.2", "docling-core": "2.110.0" },
    policy: { vlm_available: true, sends_pages_allowed: false },
    content_types: {
      "application/pdf": { pipelines: { standard: { available: true }, vlm: { available: true } } },
      "image/png": { pipelines: { standard: { available: true } } },
    },
    closed: { "PdfPipelineOptions.artifacts_path": "a path is the administrator's" },
  },
  profiles: [
    {
      profile: "native-quality", content_type: "application/pdf", converter: "native", problems: [],
      effective: { pipeline: "standard", options: { images_scale: 2.0 } },
      recognition_fingerprint: "r".repeat(64), derived_fingerprint: "d".repeat(64), updated_at: "2026-12-10T07:00:00Z",
    },
    {
      profile: "granite-full", content_type: "application/pdf", converter: "enhancement",
      problems: [{ path: "granite-full.recognition", code: "forbidden_by_policy", message: "not offered" }],
      effective: {}, recognition_fingerprint: null, derived_fingerprint: null, updated_at: "2026-12-10T07:00:00Z",
    },
  ],
};

export const queue: Queue = {
  control: {
    admission: "on", paused: false, draining: false, drained: false, converter_child: "none",
    upstream_unconfirmed: 0, upstream_last: null, upstream_acknowledged_at: null, upstream_acknowledged_by: null,
    note: "", waiting: 2, running: 1, oldest_wait_seconds: 340, not_queued: 1,
    counts: { queued: 1, waiting_runtime: 1, running: 1, not_queued: 1 },
    sentence: "This says nothing about the memory or the load of the model server.",
  },
  items: [
    {
      id: "11111111-1111-4111-8111-111111111111", document: "doc:11111111-1111-4111-8111-111111111111",
      title: "Partner price list", group: "sales", state: "waiting_runtime", attempts: 0, not_before: "2026-12-10T08:05:00Z",
      reason: null, requested_by: "admin@example.com", upstream: "not_contacted", converter_child: null,
      created_at: "2026-12-10T08:00:00Z", updated_at: "2026-12-10T08:00:00Z",
    },
    {
      id: "22222222-2222-4222-8222-222222222222", document: "doc:22222222-2222-4222-8222-222222222222",
      title: "Broken scan", group: "all", state: "failed", attempts: 3, not_before: null,
      reason: "enhancement_failed", requested_by: "admin@example.com", upstream: "unconfirmed", converter_child: "unknown",
      created_at: "2026-12-09T08:00:00Z", updated_at: "2026-12-09T09:00:00Z",
    },
  ],
  next: null,
};

export const stages: Stages = {
  document: "doc:11111111-1111-4111-8111-111111111111", group: "sales", title: "Partner price list", active_rendition: "r1",
  renditions: [
    {
      id: "r1", active: true, state: "degraded", origin: "native", reasons: ["pages_without_text"],
      created_at: "2026-12-09T09:00:00Z", first_active_at: "2026-12-09T09:02:00Z", derived_fingerprint: "d".repeat(64),
      recognition: {
        id: "rc1", attempt: 1, kind: "native", profile: "native-quality", fingerprint: "r".repeat(64), state: "succeeded",
        pages: { ok: 11, failed: 1 }, created_at: "2026-12-09T09:00:00Z", finished_at: "2026-12-09T09:01:00Z",
      },
      assessment: {
        id: "a1", outcome: "uncertain", quality_version: 2, open_findings: 2, applicable: ["source_text_layer"],
        created_at: "2026-12-09T09:01:30Z",
        checks: [{ check: "source_text_layer", outcome: "uncertain", reason: "pages_without_text", locators: 1 }],
      },
      builds: [{ id: "b1", state: "active", chunks: 40, embedded: true, created_at: "2026-12-09T09:02:00Z", activated_at: "2026-12-09T09:02:00Z" }],
    },
  ],
};

export const handlers = [
  http.get("*/api/profiles", () => HttpResponse.json(profiles)),
  http.get("*/api/enhancement/queue", () => HttpResponse.json(queue)),
  http.get("*/api/documents/:id/stages", () => HttpResponse.json(stages)),
];
