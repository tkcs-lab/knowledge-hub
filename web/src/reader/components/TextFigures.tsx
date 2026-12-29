import { Stack, Table, Text } from "@mantine/core";

type Counts = { replacement_chars: number; private_use_chars: number };

function obj(v: unknown): Record<string, unknown> | null {
  return typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
}

function num(v: unknown): number {
  return typeof v === "number" && Number.isFinite(v) && v > 0 ? v : 0;
}

function counts(v: unknown): Counts | null {
  const o = obj(v);
  if (!o) return null;
  return { replacement_chars: num(o.replacement_chars), private_use_chars: num(o.private_use_chars) };
}

function pageList(v: unknown): number[] {
  return Array.isArray(v) ? v.filter((x): x is number => typeof x === "number" && Number.isInteger(x)) : [];
}

const ROWS: [string, string][] = [
  ["markdown", "Markdown"],
  ["chunks", "Search chunks"],
  ["embedded", "Indexed text"],
];

/** Where unreadable characters are and what was repaired; `metrics` is of any shape and read with guards. */
export function TextFigures({ metrics }: { metrics: unknown }) {
  const m = obj(metrics);
  if (!m) return null;
  const integrity = obj(m.text_integrity);
  const byText = obj(integrity?.by_text);
  const rows: [string, Counts][] = [];
  if (byText) {
    for (const [key, label] of ROWS) {
      const c = counts(byText[key]);
      if (c) rows.push([label, c]);
    }
    const doc = counts(m.converter_document_chars);
    if (doc) rows.push(["Converter document", doc]);
  }
  const shown = rows.some(([label, c]) => label !== "Converter document" && (c.replacement_chars > 0 || c.private_use_chars > 0));
  const pages = pageList(integrity?.unreadable_pages);
  const pageCount = Math.max(num(integrity?.unreadable_page_count), pages.length);
  const repair = obj(m.text_repair);
  const symbols = num(repair?.symbols);
  const hyphens = num(repair?.hyphens) + num(repair?.soft_hyphens);
  const repaired = symbols + hyphens > 0;
  const ts = obj(m.table_structure);
  const unclear = num(ts?.unclear);
  const tablePages = pageList(ts?.unclear_pages);
  const tablePageCount = Math.max(num(ts?.unclear_page_count), tablePages.length);
  const marks = num(ts?.marks);
  const unclearMarks = num(ts?.unclear_marks);
  const unread = num(ts?.skipped) + num(ts?.failures);
  const notSplit = num(ts?.not_split);
  const tableShown = unclear + marks + unclearMarks + unread + notSplit > 0;
  if (!shown && !repaired && !tableShown) return null;
  return (
    <Stack gap="xs">
      {shown ? (
        <>
          <Table aria-label="Unreadable characters" withTableBorder>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Text</Table.Th>
                <Table.Th>Replacement characters</Table.Th>
                <Table.Th>Private-use characters</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map(([label, c]) => (
                <Table.Tr key={label}>
                  <Table.Td>{label}</Table.Td>
                  <Table.Td>{c.replacement_chars}</Table.Td>
                  <Table.Td>{c.private_use_chars}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
          {pages.length > 0 ? (
            <Text size="sm">
              Pages with unreadable characters: {pages.join(", ")}
              {pageCount > pages.length ? ` and ${pageCount - pages.length} more` : ""}
            </Text>
          ) : null}
        </>
      ) : null}
      {unclear > 0 ? (
        <Text size="sm">
          Tables not confirmed: {unclear}
          {tablePages.length > 0
            ? ` (pages ${tablePages.join(", ")}${tablePageCount > tablePages.length ? ` and ${tablePageCount - tablePages.length} more` : ""})`
            : ""}
        </Text>
      ) : null}
      {marks > 0 || unclearMarks > 0 ? (
        <Text size="sm">
          Checkboxes read from the page: {marks}, unclear: {unclearMarks}
        </Text>
      ) : null}
      {unread > 0 ? <Text size="sm">Tables whose checkboxes were not all read: {unread}</Text> : null}
      {notSplit > 0 ? <Text size="sm">Tables too large to split by rows: {notSplit}</Text> : null}
      {repaired ? (
        <Text size="sm">
          Repaired: {symbols} symbols, {hyphens} hyphens
        </Text>
      ) : null}
    </Stack>
  );
}

export default TextFigures;
