import { Badge, Code, Group, Paper, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import OpForm from "../components/OpForm";
import QueryState from "../components/QueryState";

const sum = (o: Record<string, number>) => Object.values(o).reduce((a, b) => a + b, 0);

export default function Groups() {
  const qc = useQueryClient();
  const groups = useQuery({ queryKey: queryKeys.admin.groups, queryFn: async () => unwrap(await adminApi.GET("/api/groups")) });
  const refresh = () => void qc.invalidateQueries({ queryKey: queryKeys.admin.groups });
  return (
    <Stack>
      <Title order={1} size="h2">Groups</Title>
      <QueryState query={groups}>
        {({ groups: rows }) => (
          <>
            {rows.length === 0 ? <Text>No groups yet.</Text> : null}
            {rows.map((g) => (
              <Paper key={g.name} withBorder p="md" component="section" aria-label={`Group ${g.name}`}>
                <Stack gap="xs">
                  <Group gap="xs">
                    <Title order={2} size="h3">{g.name}</Title>
                    {g.archived ? <Badge color="gray">Archived</Badge> : null}
                    {g.local_only || g.local_only_applied ? <Badge color="grape">Local only</Badge> : null}
                    {g.local_only !== g.local_only_applied ? <Badge color="orange">Not applied yet</Badge> : null}
                  </Group>
                  <Table aria-label={`Statistics of ${g.name}`}>
                    <Table.Tbody>
                      <Table.Tr><Table.Th>Documents</Table.Th><Table.Td>{sum(g.stats.documents)}</Table.Td><Table.Th>Stale</Table.Th><Table.Td>{g.stats.stale_documents}</Table.Td></Table.Tr>
                      <Table.Tr><Table.Th>Records</Table.Th><Table.Td>{g.stats.records}</Table.Td><Table.Th>Outdated</Table.Th><Table.Td>{g.stats.outdated_records}</Table.Td></Table.Tr>
                      <Table.Tr><Table.Th>Chunks</Table.Th><Table.Td>{sum(g.stats.chunks)}</Table.Td><Table.Th>Embedded</Table.Th><Table.Td>{g.stats.embedded_chunks}</Table.Td></Table.Tr>
                    </Table.Tbody>
                  </Table>
                  <Text>Members: {g.members.join(", ") || "none"}</Text>
                  <Text>Approvers: {g.approvers.join(", ") || "none"}</Text>
                  <Text size="sm" c="dimmed">Directory (read-only)</Text>
                  {Object.keys(g.directory).length === 0 ? <Text size="sm">No directory group.</Text> : (
                    Object.entries(g.directory).map(([ref, d]) => (
                      <Text size="sm" key={ref}><Code>{ref}</Code> members: {d.members.join(", ") || "none"}; approvers: {d.approvers.join(", ") || "none"}</Text>
                    ))
                  )}
                  <Group align="flex-start">
                    {g.archived ? (
                      <OpForm op="group.unarchive" fixed={{ name: g.name }} submitLabel="Unarchive" onApplied={refresh} />
                    ) : (
                      <OpForm op="group.archive" fixed={{ name: g.name }} submitLabel="Archive" onApplied={refresh} />
                    )}
                    <OpForm op="group.remove" fixed={{ name: g.name, confirm: true }} submitLabel="Remove" onApplied={refresh} />
                  </Group>
                  <Group align="flex-start">
                    <OpForm op="approver.add" fixed={{ group: g.name }} fields={[{ name: "login", label: "Approver login" }]} submitLabel="Add approver" onApplied={refresh} />
                    <OpForm op="approver.remove" fixed={{ group: g.name }} fields={[{ name: "login", label: "Approver to remove" }]} submitLabel="Remove approver" onApplied={refresh} />
                  </Group>
                </Stack>
              </Paper>
            ))}
            <Title order={2} size="h3">Add a group</Title>
            <OpForm
              op="group.add"
              fields={[
                { name: "name", label: "Group name" },
                { name: "members", label: "Members (comma separated logins)", list: true },
                { name: "approvers", label: "Approvers (comma separated logins)", list: true },
              ]}
              submitLabel="Add group"
              onApplied={refresh}
            />
          </>
        )}
      </QueryState>
    </Stack>
  );
}
