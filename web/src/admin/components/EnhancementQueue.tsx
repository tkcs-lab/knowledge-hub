import { Alert, Badge, Group, Loader, Paper, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { components } from "../../shared/api/admin-schema";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import OpForm from "./OpForm";

type Control = components["schemas"]["QueueControl"];
type Row = components["schemas"]["QueueRow"];
type State = Row["state"];

const LABEL: Record<State, string> = {
  not_queued: "Not queued",
  queued: "Queued",
  running: "Running",
  waiting_runtime: "Waiting for the model runtime",
  succeeded: "Succeeded",
  failed: "Failed",
  cancelled: "Cancelled",
};
const COLOR: Record<State, string> = {
  not_queued: "gray", queued: "blue", running: "blue", waiting_runtime: "yellow", succeeded: "green", failed: "red", cancelled: "gray",
};

export function waitText(seconds: number): string {
  if (seconds <= 0) return "nothing waits";
  if (seconds < 120) return `${seconds} s`;
  if (seconds < 7200) return `${Math.round(seconds / 60)} min`;
  return `${Math.round(seconds / 3600)} h`;
}

/** The four statements of 3.8, each as its own line; none is inferred from another. */
export function Statements({ c }: { c: Control }) {
  const lines: { key: string; on: boolean; text: string }[] = [
    { key: "admission", on: c.admission === "on", text: c.admission === "on" ? "Admission: on. New requests enter the queue." : "Admission: off. No new request enters the queue; running and waiting ones are untouched." },
    { key: "drained", on: c.drained, text: c.drained ? "Drained: the queue is paused or draining and no job is running." : "Not drained: a job may still run, or the queue is neither paused nor draining." },
    {
      key: "converter",
      on: c.converter_child === "terminated",
      text:
        c.converter_child === "terminated"
          ? "Converter stopped: the converter confirmed that the process group of the job is gone."
          : c.converter_child === "unknown"
            ? "Converter stop not confirmed: the state of the converter's process is unknown."
            : "No converter stop is recorded.",
    },
    {
      key: "upstream",
      on: c.upstream_unconfirmed === 0,
      text:
        c.upstream_unconfirmed > 0
          ? `Model server not confirmed: ${c.upstream_unconfirmed} run${c.upstream_unconfirmed === 1 ? "" : "s"} did not end with a full answer${c.upstream_last ? `, the last at ${c.upstream_last}` : ""}.`
          : "Model server: every run that contacted it was answered in full.",
    },
  ];
  return (
    <Stack gap={4} aria-label="Queue statements" role="list">
      {lines.map((l) => (
        <Group key={l.key} gap="xs" role="listitem" wrap="nowrap" align="flex-start">
          <Badge color={l.on ? "green" : "gray"} variant={l.on ? "filled" : "outline"}>{l.on ? "Yes" : "No"}</Badge>
          <Text>{l.text}</Text>
        </Group>
      ))}
      <Text size="sm" c="dimmed">{c.sentence}</Text>
      {c.upstream_acknowledged_at ? (
        <Text size="sm" c="dimmed">An administrator noted the model server on {c.upstream_acknowledged_at}{c.upstream_acknowledged_by ? ` (${c.upstream_acknowledged_by})` : ""}. That is a person's statement, not a measurement.</Text>
      ) : null}
    </Stack>
  );
}

export default function EnhancementQueue() {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: queryKeys.admin.queue(),
    queryFn: async () => unwrap(await adminApi.GET("/api/enhancement/queue")),
  });
  const reload = () => void qc.invalidateQueries({ queryKey: ["admin", "queue"] });
  return (
    <Stack>
      <Title order={2} size="h3">Enhancement queue</Title>
      {q.isPending ? <Loader aria-label="Loading" size="sm" /> : null}
      {q.isError ? <Alert color="red" role="alert">{q.error.message}</Alert> : null}
      {q.data ? (
        <>
          {(() => {
            const c = q.data.control;
            return (
              <>
                <Group>
                  {([["Waiting", c.waiting], ["Running", c.running], ["Not queued", c.not_queued]] as const).map(([l, v]) => (
                    <Paper key={l} withBorder p="sm"><Text size="xl" fw={700}>{v}</Text><Text size="sm" c="dimmed">{l}</Text></Paper>
                  ))}
                  <Paper withBorder p="sm"><Text size="xl" fw={700}>{waitText(c.oldest_wait_seconds)}</Text><Text size="sm" c="dimmed">Oldest wait</Text></Paper>
                </Group>
                <Text size="sm">
                  State: {c.paused ? "paused" : c.draining ? "draining" : "running"}.
                  {Object.keys(c.counts).length > 0 ? ` Rows: ${Object.entries(c.counts).map(([s, n]) => `${s.replace("_", " ")} ${n}`).join(", ")}.` : ""}
                </Text>
                <Statements c={c} />
                <Title order={3} size="h4">Controls</Title>
                <Group align="flex-start">
                  <OpForm op="enhancement.admission" fixed={{ state: c.admission === "on" ? "off" : "on" }} submitLabel={c.admission === "on" ? "Stop admission" : "Start admission"} onApplied={reload} />
                  <OpForm op="enhancement.pause" submitLabel="Pause" disabled={c.paused} onApplied={reload} />
                  <OpForm op="enhancement.drain" submitLabel="Drain" disabled={c.draining} onApplied={reload} />
                  <OpForm op="enhancement.resume" submitLabel="Resume" disabled={!c.paused && !c.draining} onApplied={reload} />
                </Group>
              </>
            );
          })()}
          <Title order={3} size="h4">Requests</Title>
          {q.data.items.length === 0 ? (
            <Text>No enhancement requests.</Text>
          ) : (
            <Table aria-label="Enhancement requests" withRowBorders>
              <Table.Thead>
                <Table.Tr>{["Document", "Group", "State", "Attempts", "Reason", "Requested by", "Updated", ""].map((h) => <Table.Th key={h}>{h}</Table.Th>)}</Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {q.data.items.map((r) => (
                  <Table.Tr key={r.id}>
                    <Table.Td>{r.title ?? r.document}</Table.Td>
                    <Table.Td>{r.group}</Table.Td>
                    <Table.Td><Badge color={COLOR[r.state]}>{LABEL[r.state]}</Badge></Table.Td>
                    <Table.Td>{r.attempts}</Table.Td>
                    <Table.Td>{r.reason ?? ""}</Table.Td>
                    <Table.Td>{r.requested_by}</Table.Td>
                    <Table.Td>{r.updated_at ?? ""}</Table.Td>
                    <Table.Td>
                      <Group gap="xs" wrap="nowrap">
                        {["queued", "waiting_runtime", "not_queued", "running"].includes(r.state) ? (
                          <OpForm op="enhancement.cancel" fixed={{ enhancement_id: r.id }} submitLabel="Cancel" confirmText={`Cancel the request for ${r.title ?? r.document}?`} onApplied={reload} />
                        ) : null}
                        {r.state === "failed" || r.state === "cancelled" ? (
                          <OpForm op="enhancement.retry" fixed={{ enhancement_id: r.id }} submitLabel="Retry" onApplied={reload} />
                        ) : null}
                      </Group>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}
          {q.data.next !== null ? <Text size="sm" c="dimmed">Only the newest requests are shown.</Text> : null}
        </>
      ) : null}
    </Stack>
  );
}
