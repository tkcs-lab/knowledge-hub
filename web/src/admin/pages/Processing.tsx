import { Badge, Button, Code, Drawer, Select, Stack, Text, Title } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { components } from "../../shared/api/admin-schema";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import DataTable, { type DataColumn } from "../../shared/components/DataTable";
import OpForm from "../components/OpForm";

type Row = components["schemas"]["RenditionRow"];
type State = Row["state"];
const STATES: State[] = ["queued", "running", "passed", "degraded", "failed", "superseded"];
const COLORS: Record<State, string> = { queued: "gray", running: "blue", passed: "green", degraded: "yellow", failed: "red", superseded: "gray" };

export default function Processing() {
  const qc = useQueryClient();
  const [state, setState] = useState<State | null>(null);
  const [before, setBefore] = useState<string | null>(null);
  const [open, setOpen] = useState<Row | null>(null);
  const params = { state: state ?? undefined, before: before ?? undefined };
  const list = useQuery({
    queryKey: queryKeys.admin.renditions(params),
    queryFn: async () => unwrap(await adminApi.GET("/api/renditions", { params: { query: params } })),
  });

  const columns: DataColumn<Row>[] = [
    { id: "title", header: "Document", cell: (r) => r.title ?? r.document },
    { id: "group", header: "Group", cell: (r) => r.group },
    { id: "state", header: "State", cell: (r) => <Badge color={COLORS[r.state]}>{r.state}</Badge> },
    { id: "type", header: "Type", cell: (r) => r.content_type ?? "" },
    { id: "created", header: "Created", cell: (r) => r.created_at },
    { id: "diag", header: "", cell: (r) => <Button size="xs" variant="default" onClick={() => setOpen(r)}>Diagnostics</Button> },
  ];

  return (
    <Stack>
      <Title order={1} size="h2">Processing</Title>
      <Select
        label="State"
        placeholder="All states"
        clearable
        data={STATES}
        value={state}
        onChange={(v) => { setState(v as State | null); setBefore(null); }}
        w={220}
      />
      {list.isError ? (
        <Text role="alert" c="red">{list.error.message}</Text>
      ) : (
        <DataTable<Row>
          label="Renditions"
          columns={columns}
          data={list.data?.items ?? []}
          loading={list.isPending}
          nextCursor={list.data?.next ?? null}
          onCursor={setBefore}
          emptyTitle="No renditions."
          getRowId={(r) => r.id}
        />
      )}

      <Title order={2} size="h3">Reprocess failed</Title>
      <OpForm
        op="documents.reprocess"
        fixed={{ all: true, retry_failed: true }}
        fields={[{ name: "limit", label: "Limit (1-10000)", number: true, required: false }]}
        summary="Preview runs a dry run and lists what would be queued again."
        submitLabel="Reprocess failed"
        onApplied={() => void qc.invalidateQueries({ queryKey: ["admin", "renditions"] })}
      />

      <Drawer opened={open !== null} onClose={() => setOpen(null)} title="Diagnostics" position="right">
        {open ? (
          <Stack gap="xs">
            <Text fw={600}>{open.title ?? open.document}</Text>
            <Text>Reasons: {open.reasons.join(", ") || "none"}</Text>
            <Text>Errors: {open.diagnostics_errors.join("; ") || "none"}</Text>
            <Text>Accepted by: {open.accepted_by ?? "nobody"}</Text>
            <Code block>{JSON.stringify({ metrics: open.metrics, versions: open.versions }, null, 2)}</Code>
          </Stack>
        ) : null}
      </Drawer>
    </Stack>
  );
}
