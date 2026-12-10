import { Checkbox, Group, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import OpForm from "../components/OpForm";
import QueryState from "../components/QueryState";

export default function People() {
  const qc = useQueryClient();
  const [fromGroups, setFromGroups] = useState(false);
  const [withApprover, setWithApprover] = useState(false);
  const groups = useQuery({ queryKey: queryKeys.admin.groups, queryFn: async () => unwrap(await adminApi.GET("/api/groups")) });
  const refresh = () => void qc.invalidateQueries({ queryKey: queryKeys.admin.groups });
  return (
    <Stack>
      <Title order={1} size="h2">People</Title>
      <QueryState query={groups}>
        {({ people, groups: rows }) => (
          <>
            {people.length === 0 ? <Text>No people yet.</Text> : (
              <Table aria-label="People">
                <Table.Thead><Table.Tr><Table.Th>Login</Table.Th><Table.Th>Email</Table.Th><Table.Th>Groups</Table.Th></Table.Tr></Table.Thead>
                <Table.Tbody>
                  {people.map((p) => (
                    <Table.Tr key={p.login}>
                      <Table.Td>{p.login}</Table.Td>
                      <Table.Td>{p.email}</Table.Td>
                      <Table.Td>{rows.filter((g) => g.members.includes(p.login)).map((g) => g.name).join(", ") || "none"}</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
            <Group align="flex-start" grow>
              <Stack gap="xs">
                <Title order={2} size="h3">Add a person</Title>
                <OpForm op="person.add" fields={[{ name: "login", label: "Login" }, { name: "email", label: "Email" }]} submitLabel="Add person" onApplied={refresh} />
              </Stack>
              <Stack gap="xs">
                <Title order={2} size="h3">Remove a person</Title>
                <Checkbox label="Also remove from groups" checked={fromGroups} onChange={(e) => setFromGroups(e.currentTarget.checked)} />
                <OpForm key={String(fromGroups)} op="person.remove" fields={[{ name: "login", label: "Login to remove" }]} fixed={{ from_groups: fromGroups }} submitLabel="Remove person" onApplied={refresh} />
              </Stack>
            </Group>
            <Group align="flex-start" grow>
              <Stack gap="xs">
                <Title order={2} size="h3">Add a member to a group</Title>
                <OpForm op="member.add" fields={[{ name: "group", label: "Group" }, { name: "login", label: "Login" }]} submitLabel="Add member" onApplied={refresh} />
              </Stack>
              <Stack gap="xs">
                <Title order={2} size="h3">Remove a member from a group</Title>
                <Checkbox label="Also remove as approver" checked={withApprover} onChange={(e) => setWithApprover(e.currentTarget.checked)} />
                <OpForm key={String(withApprover)} op="member.remove" fields={[{ name: "group", label: "Group" }, { name: "login", label: "Login" }]} fixed={{ with_approver: withApprover }} submitLabel="Remove member" onApplied={refresh} />
              </Stack>
            </Group>
          </>
        )}
      </QueryState>
    </Stack>
  );
}
