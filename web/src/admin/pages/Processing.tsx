import { Alert, Badge, Button, Code, Drawer, Loader, Select, Stack, Table, Tabs, Text, TextInput, Title } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { components } from "../../shared/api/admin-schema";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import DataTable, { type DataColumn } from "../../shared/components/DataTable";
import EnhancementQueue from "../components/EnhancementQueue";
import OpForm from "../components/OpForm";
import ProfileEditor from "../components/ProfileEditor";

type Stages = components["schemas"]["DocumentStages"];
type ScopeKind = "all" | "doc" | "group";
const REPEATS = [
  { op: "processing.rederive", title: "Derive again", note: "Chunks and the derived text again from the stored recognition; no recognition runs." },
  { op: "processing.reassess", title: "Assess again", note: "The quality checks again on the stored text." },
  { op: "processing.reindex", title: "Rebuild the index", note: "The search index of the stored text again." },
] as const;

/** Stages of one document: recognition, assessment and builds, read from the stored rows. */
export function StagesView({ document }: { document: string }) {
  const q = useQuery({
    queryKey: queryKeys.admin.stages(document),
    queryFn: async () => unwrap(await adminApi.GET("/api/documents/{id}/stages", { params: { path: { id: document } } })),
  });
  if (q.isPending) return <Loader aria-label="Loading stages" size="sm" />;
  if (q.isError) return <Alert color="red" role="alert">{q.error.message}</Alert>;
  const d: Stages = q.data;
  if (d.renditions.length === 0) return <Text>No stage has run for this document.</Text>;
  return (
    <Stack gap="xs">
      {d.renditions.map((r) => (
        <Stack key={r.id} gap={2}>
          <Text fw={600}>Text {r.id}{r.active ? " (active)" : ""}, {r.origin}: {r.state}</Text>
          <Text size="sm">Recognition: {r.recognition ? `${r.recognition.profile}, ${r.recognition.kind}, ${r.recognition.state}, attempt ${r.recognition.attempt}; pages ${Object.entries(r.recognition.pages).map(([k, n]) => `${k} ${n}`).join(", ") || "none"}` : "none"}</Text>
          {r.assessment ? (
            <>
              <Text size="sm">Assessment: {r.assessment.outcome}, quality version {r.assessment.quality_version}, {r.assessment.open_findings} open finding{r.assessment.open_findings === 1 ? "" : "s"}</Text>
              {r.assessment.checks.length > 0 ? (
                <Table aria-label={`Checks of ${r.id}`} withRowBorders>
                  <Table.Thead><Table.Tr><Table.Th>Check</Table.Th><Table.Th>Outcome</Table.Th><Table.Th>Reason</Table.Th><Table.Th>Places</Table.Th></Table.Tr></Table.Thead>
                  <Table.Tbody>
                    {r.assessment.checks.map((c, i) => (
                      <Table.Tr key={i}><Table.Td>{c.check ?? ""}</Table.Td><Table.Td>{c.outcome ?? ""}</Table.Td><Table.Td>{c.reason ?? ""}</Table.Td><Table.Td>{c.locators}</Table.Td></Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              ) : null}
            </>
          ) : (
            <Text size="sm">Assessment: none yet</Text>
          )}
          <Text size="sm">Builds: {r.builds.map((b) => `${b.state}${b.chunks !== null ? `, ${b.chunks} chunks` : ""}${b.embedded ? "" : ", not embedded"}`).join("; ") || "none"}</Text>
        </Stack>
      ))}
    </Stack>
  );
}

/** One repeat action: pick what it covers, preview, then apply with the digest of the preview. */
export function RepeatAction({ op, title, note, onApplied }: { op: string; title: string; note: string; onApplied: () => void }) {
  const [kind, setKind] = useState<ScopeKind>("all");
  const [value, setValue] = useState("");
  const v = value.trim();
  const fixed = kind === "all" ? { all: true } : { [kind]: v };
  return (
    <Stack gap="xs" aria-label={title} role="group">
      <Title order={3} size="h4">{title}</Title>
      <Text size="sm" c="dimmed">{note}</Text>
      <Select
        label="Covers"
        data={[{ value: "all", label: "All documents" }, { value: "doc", label: "One document" }, { value: "group", label: "One group" }]}
        value={kind}
        allowDeselect={false}
        onChange={(k) => { setKind((k ?? "all") as ScopeKind); setValue(""); }}
        w={220}
      />
      {kind === "all" ? null : <TextInput label={kind === "doc" ? "Document id (doc:...)" : "Group"} value={value} onChange={(e) => setValue(e.currentTarget.value)} />}
      <OpForm
        op={op}
        fixed={fixed}
        disabled={kind !== "all" && v === ""}
        requirePreview
        submitLabel={title}
        alwaysConfirm
        confirmText={`${title} for ${kind === "all" ? "all documents" : `${kind === "doc" ? "document" : "group"} ${v}`}?`}
        onApplied={onApplied}
      />
    </Stack>
  );
}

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

  const reloadStages = () => void qc.invalidateQueries({ queryKey: ["admin", "stages"] });
  const renditionsTab = (
    <Stack>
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

      <Title order={2} size="h3">Repeat a stage</Title>
      {REPEATS.map((r) => <RepeatAction key={r.op} {...r} onApplied={reloadStages} />)}

      <Title order={2} size="h3">Backfill</Title>
      <Text size="sm" c="dimmed">Moves documents from the older text to the stages. Preview lists what it would do; applying needs its own confirmation.</Text>
      <OpForm op="processing.backfill_preview" fields={[{ name: "limit", label: "Limit", number: true, required: false }]} submitLabel="Preview backfill" confirmText="Run the backfill preview? It changes nothing." />
      <OpForm op="processing.backfill_apply" fixed={{ confirm: true }} fields={[{ name: "limit", label: "Limit", number: true, required: false }]} submitLabel="Apply backfill" confirmText="Apply the backfill? Run the preview first." onApplied={reloadStages} />
      <OpForm op="processing.backfill_revert" fixed={{ confirm: true }} submitLabel="Revert backfill" confirmText="Revert the backfill?" onApplied={reloadStages} />

      <Drawer opened={open !== null} onClose={() => setOpen(null)} title="Diagnostics" position="right">
        {open ? (
          <Stack gap="xs">
            <Text fw={600}>{open.title ?? open.document}</Text>
            <Text>Reasons: {open.reasons.join(", ") || "none"}</Text>
            <Text>Errors: {open.diagnostics_errors.join("; ") || "none"}</Text>
            <Text>Accepted by: {open.accepted_by ?? "nobody"}</Text>
            <Code block>{JSON.stringify({ metrics: open.metrics, versions: open.versions }, null, 2)}</Code>
            <Title order={3} size="h5">Stages</Title>
            <StagesView document={open.document} />
          </Stack>
        ) : null}
      </Drawer>
    </Stack>
  );
  return (
    <Stack>
      <Title order={1} size="h2">Processing</Title>
      <Tabs defaultValue="renditions" keepMounted={false}>
        <Tabs.List aria-label="Processing sections">
          <Tabs.Tab value="renditions">Renditions</Tabs.Tab>
          <Tabs.Tab value="profiles">Profiles</Tabs.Tab>
          <Tabs.Tab value="queue">Enhancement queue</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="renditions" pt="md">{renditionsTab}</Tabs.Panel>
        <Tabs.Panel value="profiles" pt="md"><ProfileEditor /></Tabs.Panel>
        <Tabs.Panel value="queue" pt="md"><EnhancementQueue /></Tabs.Panel>
      </Tabs>
    </Stack>
  );
}
