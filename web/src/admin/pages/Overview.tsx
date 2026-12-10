import { Alert, Badge, Group, Paper, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import QueryState from "../components/QueryState";

const COLORS = { ok: "green", warn: "yellow", fail: "red", "n/a": "gray" } as const;
const LABELS = { ok: "OK", warn: "Warning", fail: "Failing", "n/a": "Not applicable" } as const;

function Counter({ label, value, color }: { label: string; value: number; color?: string }) {
  return (
    <Paper withBorder p="sm">
      <Text size="xl" fw={700} c={color}>{value}</Text>
      <Text size="sm" c="dimmed">{label}</Text>
    </Paper>
  );
}

export default function Overview() {
  const health = useQuery({ queryKey: queryKeys.admin.health, queryFn: async () => unwrap(await adminApi.GET("/api/health")), refetchInterval: 15_000 });
  const pipeline = useQuery({ queryKey: queryKeys.admin.pipeline, queryFn: async () => unwrap(await adminApi.GET("/api/pipeline")) });
  const me = useQuery({ queryKey: queryKeys.admin.me, queryFn: async () => unwrap(await adminApi.GET("/api/me")) });

  return (
    <Stack>
      <Title order={1} size="h2">Overview</Title>

      <Title order={2} size="h3">Health</Title>
      <QueryState query={health}>
        {(data) => {
          const drift = data.checks.find((c) => c.id === "hub" && c.status !== "ok");
          return (
            <>
              {drift ? <Alert color="yellow" title="Policy drift">{drift.detail || "The hub does not run the configuration on disk."}</Alert> : null}
              {data.checks.length === 0 ? <Text>No health checks.</Text> : (
                <Table aria-label="Health checks">
                  <Table.Thead><Table.Tr><Table.Th>Check</Table.Th><Table.Th>Status</Table.Th><Table.Th>Detail</Table.Th></Table.Tr></Table.Thead>
                  <Table.Tbody>
                    {data.checks.map((c) => (
                      <Table.Tr key={c.id}>
                        <Table.Td>{c.id}</Table.Td>
                        <Table.Td><Badge color={COLORS[c.status]}>{LABELS[c.status]}</Badge></Table.Td>
                        <Table.Td>{c.detail}</Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              )}
            </>
          );
        }}
      </QueryState>

      <Title order={2} size="h3">Pipeline</Title>
      <QueryState query={pipeline}>
        {(p) => (
          <Group>
            <Counter label="Queued" value={p.jobs.queued} />
            <Counter label="Running" value={p.jobs.running} />
            <Counter label="Failed, retrying" value={p.jobs.failed_retrying} color={p.jobs.failed_retrying > 0 ? "yellow" : undefined} />
            <Counter label="Failed, dead" value={p.jobs.failed_dead} color={p.jobs.failed_dead > 0 ? "red" : undefined} />
            <Counter label="Records without chunks" value={p.records_without_chunks} />
          </Group>
        )}
      </QueryState>

      <Title order={2} size="h3">Configuration</Title>
      <QueryState query={me}>
        {(m) => (
          <Text>
            Config digest: <code>{m.config_sha256 ?? "none"}</code>
          </Text>
        )}
      </QueryState>
    </Stack>
  );
}
