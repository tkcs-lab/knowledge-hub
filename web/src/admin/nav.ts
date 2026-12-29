export interface AdminNavEntry {
  key: string;
  label: string;
  to: string;
}

/** The admin navigation of 3.3 (routes of 3.4). */
export const adminNav: AdminNavEntry[] = [
  { key: "overview", label: "Overview", to: "/" },
  { key: "groups", label: "Groups", to: "/groups" },
  { key: "people", label: "People", to: "/people" },
  { key: "labels", label: "Labels", to: "/labels" },
  { key: "documents", label: "Documents", to: "/documents" },
  { key: "datasets", label: "Datasets", to: "/datasets" },
  { key: "authority", label: "Authority and policies", to: "/authority" },
  { key: "processing", label: "Processing", to: "/processing" },
  { key: "pipeline", label: "Pipeline", to: "/pipeline" },
  { key: "keys", label: "Hub keys", to: "/keys" },
  { key: "audit", label: "Audit", to: "/audit" },
  { key: "usage", label: "Usage", to: "/usage" },
];
