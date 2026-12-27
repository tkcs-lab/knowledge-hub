import { Badge, Group, List, Stack, Table, Text } from "@mantine/core";
import type { components } from "../../shared/api/schema";
import { qualityReasons, reasonText } from "./reasons";
import { TextFigures } from "./TextFigures";

type Rendition = components["schemas"]["RenditionSummary"];

const STATES: Record<Rendition["state"], string> = {
  queued: "Queued",
  running: "Running",
  passed: "Passed",
  degraded: "Degraded",
  failed: "Failed",
  superseded: "Superseded",
};

function versionsOf(versions: unknown): [string, string][] {
  if (typeof versions !== "object" || versions === null) return [];
  return Object.entries(versions as Record<string, unknown>).map(([k, v]) => [k, String(v)]);
}

export function ProcessingTab({ rendition }: { rendition: Rendition | null }) {
  if (!rendition) return <Text>This document has no processed original.</Text>;
  const reasons = qualityReasons(rendition.quality);
  const versions = versionsOf(rendition.versions);
  return (
    <Stack>
      <Group>
        <Text fw={600}>Rendition</Text>
        <Badge variant="light" color={rendition.state === "passed" ? "green" : "yellow"} tt="none">
          {STATES[rendition.state]}
        </Badge>
      </Group>
      <Text size="sm">Created {rendition.created_at}</Text>
      {rendition.accepted_by ? <Text size="sm">Accepted by {rendition.accepted_by}</Text> : null}
      {reasons.length > 0 ? (
        <Stack gap={4}>
          <Text fw={600}>Reasons</Text>
          <List size="sm">
            {reasons.map((c) => (
              <List.Item key={c}>{reasonText(c)}</List.Item>
            ))}
          </List>
        </Stack>
      ) : null}
      <TextFigures metrics={(rendition.quality as { metrics?: unknown } | null | undefined)?.metrics} />
      {versions.length > 0 ? (
        <Table aria-label="Converter versions" withTableBorder>
          <Table.Tbody>
            {versions.map(([k, v]) => (
              <Table.Tr key={k}>
                <Table.Th w={200}>{k}</Table.Th>
                <Table.Td>{v}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      ) : null}
    </Stack>
  );
}

export default ProcessingTab;
