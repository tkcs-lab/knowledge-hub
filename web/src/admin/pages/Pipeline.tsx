import { Badge, Group, Paper, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import OpForm from "../components/OpForm";
import QueryState from "../components/QueryState";

/** The stage a job kind belongs to; a kind that is not listed is shown as it is. */
export const STAGE: Record<string, string> = {
  process_revision: "Recognise, derive and assess",
  build_index: "Build the index",
  index_document: "Index a document",
  embed_record: "Embed a record",
  index_record: "Index a record",
  dataset_refresh: "Refresh a dataset",
  validate_profiles: "Check a profile",
};

export default function Pipeline() {
  const qc = useQueryClient();
  const pipeline = useQuery({ queryKey: queryKeys.admin.pipeline, queryFn: async () => unwrap(await adminApi.GET("/api/pipeline")) });
  const reload = () => void qc.invalidateQueries({ queryKey: queryKeys.admin.pipeline });
  return (
    <Stack>
      <Title order={1} size="h2">Pipeline</Title>
      <QueryState query={pipeline}>
        {(p) => (
          <>
            <Group>
              {([["Queued", p.jobs.queued], ["Running", p.jobs.running], ["Done", p.jobs.done], ["Failed, retrying", p.jobs.failed_retrying], ["Failed, dead", p.jobs.failed_dead]] as const).map(([l, v]) => (
                <Paper key={l} withBorder p="sm"><Text size="xl" fw={700}>{v}</Text><Text size="sm" c="dimmed">{l}</Text></Paper>
              ))}
            </Group>
            <Text>
              Oldest queued job: {p.oldest_queued_age_s === null ? "none queued" : `${Math.round(p.oldest_queued_age_s)} s`}. Stuck running jobs: {p.stuck_running}. Records without chunks: {p.records_without_chunks}.
            </Text>

            <Title order={2} size="h3">Failed jobs</Title>
            {p.failed.length === 0 ? <Text>No failed jobs.</Text> : (
              <Table aria-label="Failed jobs">
                <Table.Thead><Table.Tr>{["Id", "Stage", "Attempts", "State", "Error", "Created", ""].map((h) => <Table.Th key={h}>{h}</Table.Th>)}</Table.Tr></Table.Thead>
                <Table.Tbody>
                  {p.failed.map((j) => (
                    <Table.Tr key={j.id}>
                      <Table.Td>{j.id}</Table.Td>
                      <Table.Td>{STAGE[j.kind] ?? j.kind}</Table.Td>
                      <Table.Td>{j.attempts}</Table.Td>
                      <Table.Td><Badge color={j.dead ? "red" : "yellow"}>{j.dead ? "dead" : "retrying"}</Badge></Table.Td>
                      <Table.Td>{j.last_error}</Table.Td>
                      <Table.Td>{j.created_at ?? ""}</Table.Td>
                      <Table.Td>
                        {j.dead ? <OpForm op="jobs.retry" fixed={{ ids: [j.id] }} submitLabel="Retry" onApplied={reload} /> : null}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}

            <Title order={2} size="h3">Operations</Title>
            <Group align="flex-start">
              {p.stuck_running > 0 ? <OpForm op="jobs.reclaim" submitLabel="Reclaim stuck jobs" onApplied={reload} /> : null}
              <OpForm op="embeddings.requeue" submitLabel="Queue embeddings" onApplied={reload} />
              <OpForm op="documents.reindex" submitLabel="Reindex documents" confirmText="Queue the indexing of all published documents?" onApplied={reload} />
            </Group>

            <Title order={2} size="h3">Move an item</Title>
            <OpForm
              op="item.move"
              fields={[
                { name: "id", label: "Item id (rec:... or doc:...)" },
                { name: "from_group", label: "From group" },
                { name: "to_group", label: "To group" },
              ]}
              submitLabel="Move"
              confirmText="Move this item?"
              onApplied={reload}
            />
          </>
        )}
      </QueryState>
    </Stack>
  );
}
