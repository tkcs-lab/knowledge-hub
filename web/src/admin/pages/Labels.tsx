import { Badge, Group, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import OpForm from "../components/OpForm";
import QueryState from "../components/QueryState";

export default function Labels() {
  const qc = useQueryClient();
  const labels = useQuery({ queryKey: queryKeys.admin.labels, queryFn: async () => unwrap(await adminApi.GET("/api/labels")) });
  const config = useQuery({ queryKey: queryKeys.admin.uiConfig, queryFn: async () => unwrap(await adminApi.GET("/api/ui/config")) });
  const prefixes = config.data?.facets.map((f) => f.prefix) ?? [];
  const refresh = () => void qc.invalidateQueries({ queryKey: queryKeys.admin.labels });
  return (
    <Stack>
      <Title order={1} size="h2">Labels</Title>
      <QueryState query={labels}>
        {({ labels: rows }) => (
          <>
            {rows.length === 0 ? <Text>No labels yet.</Text> : (
              <Table aria-label="Labels">
                <Table.Thead><Table.Tr>{["Label", "Description", "Documents", "Records", "State", "Actions"].map((h) => <Table.Th key={h}>{h}</Table.Th>)}</Table.Tr></Table.Thead>
                <Table.Tbody>
                  {rows.map((l) => (
                    <Table.Tr key={l.name}>
                      <Table.Td>
                        <Group gap="xs">
                          <Text>{l.name}</Text>
                          {prefixes.some((p) => l.name.startsWith(p)) ? <Badge color="blue">Facet</Badge> : null}
                        </Group>
                      </Table.Td>
                      <Table.Td>{l.description}</Table.Td>
                      <Table.Td>{l.documents}</Table.Td>
                      <Table.Td>{l.records}</Table.Td>
                      <Table.Td>{l.archived ? "Archived" : "Active"}</Table.Td>
                      <Table.Td>
                        <Stack gap="xs">
                          <OpForm op="label.describe" fixed={{ name: l.name }} fields={[{ name: "description", label: `Description of ${l.name}`, value: l.description }]} submitLabel="Describe" onApplied={refresh} />
                          <Group gap="xs" align="flex-start">
                            {l.archived ? (
                              <OpForm op="label.unarchive" fixed={{ name: l.name }} submitLabel="Unarchive" onApplied={refresh} />
                            ) : (
                              <OpForm op="label.archive" fixed={{ name: l.name }} submitLabel="Archive" onApplied={refresh} />
                            )}
                            <OpForm op="label.remove" fixed={{ name: l.name }} submitLabel="Remove" onApplied={refresh} />
                          </Group>
                        </Stack>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
            <Title order={2} size="h3">Add a label</Title>
            <OpForm op="label.add" fields={[{ name: "name", label: "Label name" }, { name: "description", label: "Description" }]} submitLabel="Add label" onApplied={refresh} />
          </>
        )}
      </QueryState>
    </Stack>
  );
}
