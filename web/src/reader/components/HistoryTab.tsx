import { Alert, Anchor, Button, Checkbox, Group, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { diffLines } from "diff";
import { useState } from "react";
import { Link } from "react-router";
import { hubApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import AuthorityBadge from "../../shared/components/AuthorityBadge";
import LifecycleBadge from "../../shared/components/LifecycleBadge";
import { DiffView, type DiffLine } from "./DiffView";

async function content(id: string, revision: number) {
  return unwrap(
    await hubApi.GET("/api/v1/documents/{id}/content", { params: { path: { id }, query: { revision } } }),
  );
}

/** A line diff of two texts as DiffView lines. */
export function lineDiff(before: string, after: string): DiffLine[] {
  const lines: DiffLine[] = [];
  for (const part of diffLines(before, after)) {
    const kind: DiffLine["kind"] = part.added ? "add" : part.removed ? "del" : "context";
    const texts = part.value.replace(/\n$/, "").split("\n");
    for (const text of texts) lines.push({ kind, text });
  }
  return lines;
}

interface Props {
  /** The bare UUID of the document. */
  id: string;
}

export function HistoryTab({ id }: Props) {
  const [picked, setPicked] = useState<number[]>([]);
  const [compare, setCompare] = useState<[number, number] | null>(null);
  const revisions = useQuery({
    queryKey: queryKeys.documentRevisions(id),
    queryFn: async () =>
      unwrap(await hubApi.GET("/api/v1/documents/{id}/revisions", { params: { path: { id } } })),
  });
  const diff = useQuery({
    queryKey: ["document", id, "diff", compare],
    enabled: compare !== null,
    queryFn: async () => {
      const [from, to] = compare as [number, number];
      const [a, b] = await Promise.all([content(id, from), content(id, to)]);
      return lineDiff(a.body, b.body);
    },
  });

  if (revisions.error) return <Alert color="red">The history could not be loaded.</Alert>;
  if (!revisions.data) return <Text c="dimmed">Loading…</Text>;

  const toggle = (n: number, on: boolean) => {
    setCompare(null);
    setPicked(on ? [...picked, n].slice(-2) : picked.filter((p) => p !== n));
  };
  const [older, newer] = [...picked].sort((a, b) => a - b);

  return (
    <Stack>
      <Table.ScrollContainer minWidth={0} type="native" tabIndex={0} role="region" aria-label="Revisions">
        <Table aria-label="Revisions">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Compare</Table.Th>
              <Table.Th>Revision</Table.Th>
              <Table.Th>State</Table.Th>
              <Table.Th>Authority</Table.Th>
              <Table.Th>Approved by</Table.Th>
              <Table.Th>Published</Table.Th>
              <Table.Th>Summary</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {revisions.data.items.map((r) => (
              <Table.Tr key={r.number}>
                <Table.Td>
                  <Checkbox
                    aria-label={`Compare revision ${r.number}`}
                    checked={picked.includes(r.number)}
                    onChange={(e) => toggle(r.number, e.currentTarget.checked)}
                  />
                </Table.Td>
                <Table.Td>
                  <Anchor component={Link} to={`/doc/${id}/v/${r.number}`}>
                    Revision {r.number}
                  </Anchor>
                </Table.Td>
                <Table.Td>
                  <LifecycleBadge state={r.state} />
                </Table.Td>
                <Table.Td>
                  <AuthorityBadge name={r.published_authority ?? r.authority} />
                </Table.Td>
                <Table.Td>{r.approved_by ?? ""}</Table.Td>
                <Table.Td>{r.published_at ?? ""}</Table.Td>
                <Table.Td>{r.summary}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      <Group>
        <Button disabled={picked.length !== 2} onClick={() => setCompare([older, newer])}>
          Compare selected
        </Button>
        {picked.length !== 2 ? <Text size="sm">Select two revisions to compare.</Text> : null}
      </Group>
      {compare ? (
        <Stack gap="xs">
          <Title order={3} size="h4">
            Revision {compare[0]} to revision {compare[1]}
          </Title>
          {diff.error ? <Alert color="red">The revisions could not be compared.</Alert> : null}
          {diff.data ? <DiffView lines={diff.data} /> : diff.error ? null : <Text c="dimmed">Loading…</Text>}
        </Stack>
      ) : null}
    </Stack>
  );
}

export default HistoryTab;
