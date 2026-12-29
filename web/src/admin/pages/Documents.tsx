import { Badge, Checkbox, Group, Paper, Select, Stack, Text, TextInput, Title } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { components } from "../../shared/api/admin-schema";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import DataTable, { type DataColumn } from "../../shared/components/DataTable";
import OpForm from "../components/OpForm";

type Row = components["schemas"]["AdminDocumentRow"];
type State = Row["state"];
const STATES: State[] = ["published", "draft", "withdrawn"];
const MAX_SELECTED = 40;

const WITHDRAW_TEXT =
  "Hides the selected documents from search and reading. This cannot be undone here; to hide content reversibly, archive its group.";
const PURGE_TEXT =
  "Permanently deletes the content of withdrawn documents. It cannot be undone. Older backups still hold it.";

export default function Documents() {
  const qc = useQueryClient();
  const [state, setState] = useState<State>("published");
  const [audience, setAudience] = useState("");
  const [source, setSource] = useState("");
  const [after, setAfter] = useState<string | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const params = {
    state,
    audience: audience.trim() || undefined,
    source: source.trim() || undefined,
    after: after ?? undefined,
  };
  const list = useQuery({
    queryKey: queryKeys.admin.documents(params),
    queryFn: async () => unwrap(await adminApi.GET("/api/documents", { params: { query: params } })),
  });

  const restart = () => {
    setAfter(null);
    setSelected([]);
  };
  const toggle = (id: string, on: boolean) =>
    setSelected((cur) => (on ? (cur.includes(id) || cur.length >= MAX_SELECTED ? cur : [...cur, id]) : cur.filter((x) => x !== id)));
  const applied = () => {
    setSelected([]);
    void qc.invalidateQueries({ queryKey: ["admin", "documents"] });
  };

  const columns: DataColumn<Row>[] = [
    {
      id: "select",
      header: "Select",
      cell: (r) => (
        <Checkbox
          aria-label={`Select ${r.id}`}
          checked={selected.includes(r.id)}
          disabled={!selected.includes(r.id) && selected.length >= MAX_SELECTED}
          onChange={(e) => toggle(r.id, e.currentTarget.checked)}
        />
      ),
    },
    { id: "title", header: "Title", cell: (r) => r.title ?? "", minWidth: 160 },
    { id: "id", header: "Id", cell: (r) => r.id, nowrap: true },
    { id: "group", header: "Group", cell: (r) => r.audience },
    { id: "state", header: "State", cell: (r) => <Badge color={r.state === "published" ? "green" : "gray"}>{r.state}</Badge> },
    { id: "source", header: "Source", cell: (r) => r.source },
    { id: "ref", header: "Source reference", cell: (r) => r.source_ref },
  ];

  return (
    <Stack>
      <Title order={1} size="h2">Documents</Title>
      <Group align="flex-end">
        <Select label="State" data={STATES} value={state} allowDeselect={false} w={180}
          onChange={(v) => { setState((v as State | null) ?? "published"); restart(); }} />
        <TextInput label="Group" value={audience} onChange={(e) => { setAudience(e.currentTarget.value); restart(); }} />
        <TextInput label="Source" value={source} onChange={(e) => { setSource(e.currentTarget.value); restart(); }} />
      </Group>
      {list.isError ? (
        <Text role="alert" c="red">{list.error.message}</Text>
      ) : (
        <DataTable<Row>
          label="Documents"
          columns={columns}
          data={list.data?.items ?? []}
          loading={list.isPending}
          nextCursor={list.data?.next ?? null}
          onCursor={setAfter}
          emptyTitle="No documents."
          getRowId={(r) => r.id}
        />
      )}
      <Text size="sm" c="dimmed">{selected.length} of at most {MAX_SELECTED} selected.</Text>

      <Paper withBorder p="md" component="section" aria-label="Withdraw documents">
        <Stack gap="xs">
          <Title order={2} size="h3">Withdraw</Title>
          <OpForm op="documents.withdraw" fixed={{ docs: selected }} summary={WITHDRAW_TEXT} alwaysConfirm
            confirmText={WITHDRAW_TEXT} disabled={selected.length === 0} submitLabel="Withdraw" onApplied={applied} />
        </Stack>
      </Paper>
      <Paper withBorder p="md" component="section" aria-label="Purge documents">
        <Stack gap="xs">
          <Title order={2} size="h3">Purge</Title>
          <OpForm op="documents.purge" fixed={{ docs: selected }} summary={PURGE_TEXT} alwaysConfirm
            confirmText={PURGE_TEXT} disabled={selected.length === 0} submitLabel="Purge" onApplied={applied} />
        </Stack>
      </Paper>
    </Stack>
  );
}
