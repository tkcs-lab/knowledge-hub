/** TanStack Query keys and stale times (3.16). */

export const staleTime = {
  list: 30_000,
  config: 5 * 60_000,
  facets: 5 * 60_000,
  me: 5 * 60_000,
} as const;

type Params = Record<string, unknown> | undefined;

export const queryKeys = {
  me: ["me"] as const,
  uiConfig: ["ui-config"] as const,
  facets: ["facets"] as const,
  documents: (params?: Params) => ["documents", params ?? {}] as const,
  document: (id: string) => ["document", id] as const,
  documentContent: (id: string, revision?: number) => ["document", id, "content", revision ?? null] as const,
  documentRevisions: (id: string) => ["document", id, "revisions"] as const,
  search: (params?: Params) => ["search", params ?? {}] as const,
  record: (id: string) => ["record", id] as const,
  datasets: ["datasets"] as const,
  datasetRows: (name: string, params?: Params) => ["datasets", name, "rows", params ?? {}] as const,
  reviews: ["reviews"] as const,
  review: (rev: string) => ["reviews", rev] as const,
  admin: {
    me: ["admin", "me"] as const,
    uiConfig: ["admin", "ui-config"] as const,
    health: ["admin", "health"] as const,
    groups: ["admin", "groups"] as const,
    policies: ["admin", "policies"] as const,
    labels: ["admin", "labels"] as const,
    datasets: ["admin", "datasets"] as const,
    authority: ["admin", "authority"] as const,
    pipeline: ["admin", "pipeline"] as const,
    documents: (params?: Params) => ["admin", "documents", params ?? {}] as const,
    renditions: (params?: Params) => ["admin", "renditions", params ?? {}] as const,
    rendition: (id: string) => ["admin", "renditions", id] as const,
    profiles: ["admin", "profiles"] as const,
    queue: (params?: Params) => ["admin", "queue", params ?? {}] as const,
    stages: (id: string) => ["admin", "stages", id] as const,
    keys: ["admin", "keys"] as const,
    audit: (params?: Params) => ["admin", "audit", params ?? {}] as const,
    usage: (days?: number) => ["admin", "usage", days ?? 30] as const,
    op: (id: string) => ["admin", "ops", id] as const,
  },
} as const;
