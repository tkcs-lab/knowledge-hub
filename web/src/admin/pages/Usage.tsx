import { Stack, Table, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import QueryState from "../components/QueryState";

export default function Usage() {
  const usage = useQuery({ queryKey: queryKeys.admin.usage(30), queryFn: async () => unwrap(await adminApi.GET("/api/usage", { params: { query: { days: 30 } } })) });
  return (
    <Stack>
      <Title order={1} size="h2">Usage</Title>
      <Text c="dimmed">Counts for the last 30 days.</Text>
      <QueryState query={usage}>
        {(data) => (
          <>
            <Title order={2} size="h3">Days</Title>
            {data.days.length === 0 ? <Text>No usage yet.</Text> : (
              <Table aria-label="Usage by day">
                <Table.Thead><Table.Tr><Table.Th>Day</Table.Th><Table.Th>Searches</Table.Th><Table.Th>Opens</Table.Th><Table.Th>People</Table.Th></Table.Tr></Table.Thead>
                <Table.Tbody>
                  {data.days.map((d) => (
                    <Table.Tr key={d.day}><Table.Td>{d.day}</Table.Td><Table.Td>{d.searches}</Table.Td><Table.Td>{d.opens}</Table.Td><Table.Td>{d.people}</Table.Td></Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
            <Title order={2} size="h3">Top documents</Title>
            {data.top_documents.length === 0 ? <Text>No opened documents.</Text> : (
              <Table aria-label="Top documents">
                <Table.Thead><Table.Tr><Table.Th>Document</Table.Th><Table.Th>Opens</Table.Th></Table.Tr></Table.Thead>
                <Table.Tbody>
                  {data.top_documents.map((t) => (
                    <Table.Tr key={t.id}><Table.Td>{t.title ?? t.id}</Table.Td><Table.Td>{t.opens}</Table.Td></Table.Tr>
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
