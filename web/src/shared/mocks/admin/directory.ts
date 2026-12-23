import { http, HttpResponse } from "msw";
import type { components } from "../../api/admin-schema";

type GroupList = components["schemas"]["GroupList"];
type LabelList = components["schemas"]["LabelList"];
type DatasetAdminList = components["schemas"]["DatasetAdminList"];

const sha = "0".repeat(64);

export const groups: GroupList = {
  config_sha256: sha,
  people: [
    { login: "anna", email: "anna@example.com" },
    { login: "bela", email: "bela@example.com" },
    { login: "cili", email: "cili@example.com" },
  ],
  groups: [
    {
      name: "sales",
      archived: false,
      local_only: false,
      local_only_applied: false,
      members: ["anna", "bela"],
      approvers: ["anna"],
      directory: { "sales@example.com": { members: ["anna", "bela"], approvers: ["anna"] } },
      stats: {
        chunks: { document: 120, record: 40 },
        document_chars: 250000,
        documents: { current: 12, draft: 2 },
        embedded_chunks: 150,
        last_indexed_at: "2026-12-09T10:00:00Z",
        last_ingested_at: "2026-12-09T09:00:00Z",
        outdated_records: 3,
        records: 80,
        stale_documents: 1,
      },
    },
    {
      name: "legacy",
      archived: true,
      local_only: false,
      local_only_applied: false,
      members: [],
      approvers: [],
      directory: {},
      stats: {
        chunks: {}, document_chars: 0, documents: {}, embedded_chunks: 0,
        last_indexed_at: null, last_ingested_at: null, outdated_records: 0, records: 0, stale_documents: 0,
      },
    },
    {
      name: "board",
      archived: false,
      local_only: true,
      local_only_applied: false,
      members: [],
      approvers: [],
      directory: {},
      stats: {
        chunks: {}, document_chars: 0, documents: {}, embedded_chunks: 0,
        last_indexed_at: null, last_ingested_at: null, outdated_records: 0, records: 0, stale_documents: 0,
      },
    },
    {
      name: "finance",
      archived: false,
      local_only: true,
      local_only_applied: true,
      members: [],
      approvers: [],
      directory: {},
      stats: {
        chunks: {}, document_chars: 0, documents: {}, embedded_chunks: 0,
        last_indexed_at: null, last_ingested_at: null, outdated_records: 0, records: 0, stale_documents: 0,
      },
    },
  ],
};

export const labels: LabelList = {
  config_sha256: sha,
  labels: [
    { name: "product:alpha", description: "Alpha product", documents: 5, records: 2, archived: false },
    { name: "region:eu", description: "Europe", documents: 3, records: 0, archived: false },
    { name: "internal", description: "Internal use", documents: 1, records: 1, archived: true },
  ],
};

export const datasets: DatasetAdminList = {
  datasets: [
    {
      name: "partners",
      title: "Partners",
      description: "Partner companies",
      audiences: ["sales"],
      title_column: "name",
      max_outdated_percent: 20,
      history: true,
      rows_estimate: 42,
      columns: [
        { name: "name", type: "text", label: "Name", choices: [], embed: true, filterable: false, indexed: false, sensitive: false, ref_dataset: null, source_name: null },
        { name: "tier", type: "choice", label: "Tier", choices: ["gold", "silver"], embed: false, filterable: true, indexed: true, sensitive: false, ref_dataset: null, source_name: "Tier" },
      ],
    },
  ],
  audience_options: ["sales", "mgmt"],
  rules: {
    name_pattern: "^[a-z](?:_?[a-z0-9])*$",
    name_max: 40,
    title_max: 200,
    description_max: 200,
    column_pattern: "^[a-z][a-z0-9_]{0,62}$",
    column_max: 63,
  },
};

export const handlers = [
  http.get("*/api/groups", () => HttpResponse.json(groups)),
  http.get("*/api/labels", () => HttpResponse.json(labels)),
  http.get("*/api/datasets", () => HttpResponse.json(datasets)),
];
