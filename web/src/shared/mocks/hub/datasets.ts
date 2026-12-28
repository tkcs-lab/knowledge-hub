import { http, HttpResponse } from "msw";
import type { components } from "../../api/schema";

type Info = components["schemas"]["DatasetInfo"];

const column = (name: string, type: string, filterable = true) => ({
  name,
  label: name,
  type,
  filterable,
  choices: [],
  embed: false,
  indexed: false,
  ref_dataset: "",
  sensitive: false,
  source_name: name,
});

const sync = { audience: "sales", finished_at: "2026-12-01T06:00:00Z", sync_id: "s1", watermark: "2026-12-01" };

export const datasetInfos: Info[] = [
  {
    name: "sales_pipeline",
    title: "Sales pipeline",
    description: "Open deals by stage.",
    audiences: ["sales"],
    local_only: false,
    columns: [column("deal", "text"), column("stage", "text"), column("amount", "number")],
    history: true,
    last_syncs: [sync],
    rows: 4,
    rows_capped: false,
    title_column: "deal",
    watermark: "2026-12-01",
  },
  {
    name: "headcount",
    title: "Headcount",
    description: "People by team.",
    audiences: ["hr"],
    local_only: true,
    columns: [column("team", "text"), column("people", "number")],
    history: false,
    last_syncs: [],
    rows: 2,
    rows_capped: false,
    title_column: "team",
    watermark: "",
  },
];

const data: Record<string, unknown[][]> = {
  sales_pipeline: [
    ["Acme renewal", "won", 12000],
    ["Globex expansion", "open", 8000],
    ["Initech pilot", "open", 3000],
    ["Umbrella upsell", "lost", 500],
  ],
  headcount: [
    ["Sales", 14],
    ["Support", 9],
  ],
};

interface Cond {
  column: string;
  op: string;
  value: unknown;
}

function matches(v: unknown, c: Cond): boolean {
  const a = typeof v === "string" ? v.toLowerCase() : v;
  const b = typeof c.value === "string" ? c.value.toLowerCase() : c.value;
  switch (c.op) {
    case "eq":
      return a === b;
    case "ne":
      return a !== b;
    case "lt":
      return (a as number) < (b as number);
    case "le":
      return (a as number) <= (b as number);
    case "gt":
      return (a as number) > (b as number);
    case "ge":
      return (a as number) >= (b as number);
    default:
      return true;
  }
}

export function datasetRows(name: string, params: URLSearchParams): components["schemas"]["DatasetRowsAnswer"] | null {
  const info = datasetInfos.find((d) => d.name === name);
  if (!info) return null;
  const columns = info.columns.map((c) => c.name);
  let rows = [...(data[name] ?? [])];
  const where = params.get("where");
  if (where) {
    const conds = JSON.parse(where) as Cond[];
    rows = rows.filter((r) => conds.every((c) => matches(r[columns.indexOf(c.column)], c)));
  }
  for (const key of [...params.getAll("order")].reverse()) {
    const desc = key.startsWith("-");
    const i = columns.indexOf(desc ? key.slice(1) : key);
    if (i < 0) continue;
    rows.sort((x, y) => {
      const a = x[i] as number | string;
      const b = y[i] as number | string;
      return (a < b ? -1 : a > b ? 1 : 0) * (desc ? -1 : 1);
    });
  }
  const limit = Math.min(100, Number(params.get("limit") ?? 100));
  return { dataset: name, columns, rows: rows.slice(0, limit), truncated: rows.length > limit };
}

export const handlers = [
  http.get("*/api/v1/datasets", () => HttpResponse.json({ datasets: datasetInfos, saved_queries: [] })),
  http.get("*/api/v1/datasets/:name/rows", ({ params, request }) => {
    const answer = datasetRows(String(params.name), new URL(request.url).searchParams);
    return answer
      ? HttpResponse.json(answer)
      : HttpResponse.json({ error: "not_found", message: "Not found." }, { status: 404 });
  }),
];
