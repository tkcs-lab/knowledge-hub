import { Alert, Anchor, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { hubApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys, staleTime } from "../../shared/api/queries";
import StatusPage from "../../shared/components/StatusPage";
import { ConfidentialityBadge } from "../components/ConfidentialityBadge";

export default function Datasets() {
  const datasets = useQuery({
    queryKey: queryKeys.datasets,
    staleTime: staleTime.list,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/datasets")),
  });
  if (datasets.error) {
    return (
      <Alert color="red" role="alert">
        {datasets.error.message}
      </Alert>
    );
  }
  const items = datasets.data?.datasets ?? [];
  if (datasets.data && items.length === 0) return <StatusPage kind="empty" title="No datasets are available to you." />;
  return (
    <Stack>
      <Title order={1} size="h2">
        Datasets
      </Title>
      {datasets.isLoading ? <Text c="dimmed">Loading…</Text> : null}
      <Table.ScrollContainer minWidth={0} type="native" tabIndex={0} role="region" aria-label="Datasets">
        <Table>
          <Table.Caption>Datasets</Table.Caption>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Dataset</Table.Th>
              <Table.Th>Description</Table.Th>
              <Table.Th>Rows</Table.Th>
              <Table.Th>Watermark</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {items.map((d) => (
              <Table.Tr key={d.name}>
                <Table.Td>
                  <Anchor component={Link} to={`/datasets/${encodeURIComponent(d.name)}`}>
                    {d.title || d.name}
                  </Anchor>{" "}
                  <ConfidentialityBadge localOnly={d.local_only} />
                </Table.Td>
                <Table.Td>{d.description}</Table.Td>
                <Table.Td>
                  {d.rows ?? ""}
                  {d.rows_capped ? "+" : ""}
                </Table.Td>
                <Table.Td>{d.watermark}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Stack>
  );
}
