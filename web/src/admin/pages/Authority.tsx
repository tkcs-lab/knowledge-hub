import { Alert, Badge, Group, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import QueryState from "../components/QueryState";

export default function Authority() {
  const authority = useQuery({ queryKey: queryKeys.admin.authority, queryFn: async () => unwrap(await adminApi.GET("/api/authority")) });
  const policies = useQuery({ queryKey: queryKeys.admin.policies, queryFn: async () => unwrap(await adminApi.GET("/api/policies")) });

  return (
    <Stack>
      <Title order={1} size="h2">Authority and policies</Title>
      <Text c="dimmed">Read only. Change these in kh.yaml and apply the configuration.</Text>

      <Title order={2} size="h3">Authority categories</Title>
      <QueryState query={authority}>
        {(data) =>
          data.authority.length === 0 ? <Text>No authority categories.</Text> : (
            <Table aria-label="Authority categories">
              <Table.Thead><Table.Tr><Table.Th>Category</Table.Th><Table.Th>Rank</Table.Th><Table.Th>Retrieval weight</Table.Th><Table.Th>Description</Table.Th></Table.Tr></Table.Thead>
              <Table.Tbody>
                {data.authority.map((a) => (
                  <Table.Tr key={a.name}>
                    <Table.Td>{a.name}</Table.Td><Table.Td>{a.rank}</Table.Td><Table.Td>{a.weight}</Table.Td><Table.Td>{a.description ?? ""}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}
      </QueryState>

      <Group>
        <Title order={2} size="h3">Policies</Title>
        {policies.data && !policies.data.in_sync ? <Badge color="red">Drift</Badge> : null}
      </Group>
      <QueryState query={policies}>
        {(data) => (
          <>
            {!data.in_sync ? (
              <Alert color="red" title="Drift">
                The applied policies differ from the configuration on disk.
              </Alert>
            ) : null}
            {data.policies.length === 0 ? <Text>No policies.</Text> : (
              <Table aria-label="Policies">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Policy</Table.Th><Table.Th>Kind</Table.Th><Table.Th>Audience</Table.Th><Table.Th>Approver group</Table.Th>
                    <Table.Th>Maximum authority</Table.Th><Table.Th>Publish</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {data.policies.map((p) => (
                    <Table.Tr key={p.name}>
                      <Table.Td>{p.name}</Table.Td><Table.Td>{p.kind}</Table.Td><Table.Td>{p.audience}</Table.Td>
                      <Table.Td>{p.approver_group}</Table.Td><Table.Td>{p.max_authority}</Table.Td><Table.Td>{p.publish}</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
          </>
        )}
      </QueryState>
    </Stack>
  );
}
