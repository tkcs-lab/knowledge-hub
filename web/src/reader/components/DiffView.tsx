import { Anchor, Box, Code, Group, Table, Text } from "@mantine/core";
import { Fragment, useState } from "react";

export interface DiffLine {
  kind: "context" | "add" | "del" | "hunk";
  text: string;
}

const PAGE = 100;
const MARKER = /(⟨U\+[0-9A-Fa-f]{4,6}⟩)/g;

const STYLE: Record<DiffLine["kind"], { bg?: string; sign: string }> = {
  add: { bg: "var(--mantine-color-green-light)", sign: "+" },
  del: { bg: "var(--mantine-color-red-light)", sign: "-" },
  hunk: { bg: "var(--mantine-color-gray-light)", sign: "" },
  context: { sign: " " },
};

// Text nodes only; the server's ⟨U+XXXX⟩ markers for control and format characters stand out.
function withMarkers(text: string) {
  return text.split(MARKER).map((part, i) =>
    i % 2 === 1 ? (
      <mark key={i} data-marker="true" style={{ background: "var(--mantine-color-yellow-3)" }}>
        {part}
      </mark>
    ) : (
      <Fragment key={i}>{part}</Fragment>
    ),
  );
}

interface Props {
  lines: DiffLine[];
  /** The server cut the diff. */
  truncated?: boolean;
}

export function DiffView({ lines, truncated = false }: Props) {
  const [shown, setShown] = useState(PAGE);
  const visible = lines.slice(0, shown);
  return (
    <Box>
      <Table aria-label="Source diff" withTableBorder>
        <Table.Tbody>
          {visible.map((line, i) => {
            const s = STYLE[line.kind];
            return (
              <Table.Tr key={i} data-kind={line.kind} style={{ background: s.bg }}>
                <Table.Td w={24}>
                  <Code>{s.sign}</Code>
                </Table.Td>
                <Table.Td style={{ whiteSpace: "pre-wrap", fontFamily: "var(--mantine-font-family-monospace)" }}>
                  {withMarkers(line.text)}
                </Table.Td>
              </Table.Tr>
            );
          })}
        </Table.Tbody>
      </Table>
      <Group mt="xs">
        {shown < lines.length ? (
          <Anchor component="button" type="button" onClick={() => setShown(shown + PAGE)}>
            Show more
          </Anchor>
        ) : null}
        {truncated ? <Text size="sm">The diff is cut here.</Text> : null}
      </Group>
    </Box>
  );
}

export default DiffView;
