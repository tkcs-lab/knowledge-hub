import { Stack, Table, Text, Title } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import OpForm from "../components/OpForm";
import QueryState from "../components/QueryState";

const when = (iso: string | null) => (iso ? iso.slice(0, 16).replace("T", " ") : "never");

export default function Keys() {
  const qc = useQueryClient();
  const keys = useQuery({ queryKey: queryKeys.admin.keys, queryFn: async () => unwrap(await adminApi.GET("/api/keys")) });
  return (
    <Stack>
      <Title order={1} size="h2">Hub keys</Title>
      <Text c="dimmed">Create keys with kh key create.</Text>
      <QueryState query={keys}>
        {({ items }) =>
          items.length === 0 ? (
            <Text>No hub keys yet.</Text>
          ) : (
            <Table aria-label="Hub keys">
              <Table.Thead>
                <Table.Tr>
                  {["Id", "Name", "Group", "Policy", "Tools", "Created by", "Last used", "State", ""].map((h) => (
                    <Table.Th key={h}>{h}</Table.Th>
                  ))}
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {items.map((k) => (
                  <Table.Tr key={k.id}>
                    <Table.Td>{k.id}</Table.Td>
                    <Table.Td>{k.name}</Table.Td>
                    <Table.Td>{k.group}</Table.Td>
                    <Table.Td>{k.policy ?? "none"}</Table.Td>
                    <Table.Td>{k.tools.join(", ") || "all"}</Table.Td>
                    <Table.Td>{k.created_by}</Table.Td>
                    <Table.Td>{when(k.last_used_at)}</Table.Td>
                    <Table.Td>{k.revoked_at ? `Revoked ${when(k.revoked_at)}` : "Active"}</Table.Td>
                    <Table.Td>
                      {k.revoked_at ? null : (
                        <OpForm
                          op="key.revoke"
                          fixed={{ id: k.id }}
                          previewless
                          submitLabel="Revoke"
                          confirmText={`Revoke key ${k.id} (${k.name})? This cannot be undone.`}
                          onApplied={() => void qc.invalidateQueries({ queryKey: queryKeys.admin.keys })}
                        />
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )
        }
      </QueryState>
    </Stack>
  );
}
