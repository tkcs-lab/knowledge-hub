import { Alert, Button, Group, Loader, Stack, Table, Text, TextInput, Title } from "@mantine/core";
import { useInfiniteQuery } from "@tanstack/react-query";
import { useState } from "react";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";

export default function Audit() {
  const [since, setSince] = useState("");
  const [action, setAction] = useState("");
  const [target, setTarget] = useState("");
  const filters = { since: since || undefined, action: action || undefined, target: target || undefined };

  const query = useInfiniteQuery({
    queryKey: queryKeys.admin.audit(filters),
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam }) =>
      unwrap(await adminApi.GET("/api/audit", { params: { query: { ...filters, before: pageParam } } })),
    getNextPageParam: (last) => last.next ?? undefined,
  });
  const items = query.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <Stack>
      <Title order={1} size="h2">Audit</Title>
      <Group align="flex-end">
        <TextInput label="Since" type="datetime-local" value={since} onChange={(e) => setSince(e.currentTarget.value ? new Date(e.currentTarget.value).toISOString() : "")} />
        <TextInput label="Action" value={action} onChange={(e) => setAction(e.currentTarget.value)} />
        <TextInput label="Target" value={target} onChange={(e) => setTarget(e.currentTarget.value)} />
      </Group>
      {query.isPending ? <Loader aria-label="Loading" size="sm" /> : null}
      {query.isError ? <Alert color="red" role="alert">{query.error.message}</Alert> : null}
      {query.isSuccess && items.length === 0 ? <Text>No audit events.</Text> : null}
      {items.length > 0 ? (
        <Table aria-label="Audit events">
          <Table.Thead><Table.Tr><Table.Th>When</Table.Th><Table.Th>Actor</Table.Th><Table.Th>Action</Table.Th><Table.Th>Target</Table.Th><Table.Th>Detail</Table.Th></Table.Tr></Table.Thead>
          <Table.Tbody>
            {items.map((e) => (
              <Table.Tr key={e.id}>
                <Table.Td>{e.at}</Table.Td><Table.Td>{e.actor_sub ?? ""}</Table.Td><Table.Td>{e.action}</Table.Td>
                <Table.Td>{e.target ?? ""}</Table.Td><Table.Td><code>{JSON.stringify(e.detail)}</code></Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      ) : null}
      {query.hasNextPage ? (
        <Button variant="default" loading={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>Load more</Button>
      ) : null}
    </Stack>
  );
}
