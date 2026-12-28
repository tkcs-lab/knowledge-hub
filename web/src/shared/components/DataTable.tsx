import { Button, Checkbox, Group, Menu, Skeleton, Table, UnstyledButton } from "@mantine/core";
import { type RowData, columnVisibilityFeature, createColumnHelper, tableFeatures, useTable } from "@tanstack/react-table";
import { type CSSProperties, type ReactNode, useMemo, useState } from "react";
import StatusPage from "./StatusPage";

export interface DataColumn<T extends RowData> {
  id: string;
  header: string;
  cell: (row: T) => ReactNode;
  /** The column can be sorted by the server; the header becomes a button. */
  sortable?: boolean;
  /** Keep header and cells on one line (dates). */
  nowrap?: boolean;
  /** The least width in pixels, for a column of running text. */
  minWidth?: number;
}

export interface Sort {
  id: string;
  desc: boolean;
}

interface Props<T extends RowData> {
  columns: DataColumn<T>[];
  data: T[];
  /** Cursor of the page after this one (`next_cursor` of the answer), null on the last page. */
  nextCursor?: string | null;
  /** Called with the cursor of the page to load (null for the first page). */
  onCursor?: (cursor: string | null) => void;
  sort?: Sort | null;
  /** Manual sorting: the server sorts; the cursors restart. */
  onSort?: (sort: Sort | null) => void;
  loading?: boolean;
  emptyTitle?: string;
  caption?: string;
  /** The name of the scrollable region of a table without a caption. */
  label?: string;
  getRowId?: (row: T) => string;
}

const cellStyle = (c?: { nowrap?: boolean; minWidth?: number }): CSSProperties => ({
  whiteSpace: c?.nowrap ? "nowrap" : undefined,
  minWidth: c?.minWidth,
});

const features = tableFeatures({ columnVisibilityFeature });

export function DataTable<T extends RowData>({
  columns,
  data,
  nextCursor = null,
  onCursor,
  sort = null,
  onSort,
  loading = false,
  emptyTitle = "Nothing to show.",
  caption,
  label,
  getRowId,
}: Props<T>) {
  // The cursors of the pages visited, the current page last; the first page has the cursor null.
  const [cursors, setCursors] = useState<(string | null)[]>([null]);

  const defs = useMemo(() => {
    const helper = createColumnHelper<typeof features, T>();
    return columns.map((c) =>
      helper.display({ id: c.id, header: c.header, cell: (ctx) => c.cell(ctx.row.original) }),
    );
  }, [columns]);

  const table = useTable({
    features,
    columns: defs,
    data,
    getRowId: getRowId ? (row) => getRowId(row) : undefined,
  });

  const next = () => {
    if (nextCursor == null) return;
    setCursors((c) => [...c, nextCursor]);
    onCursor?.(nextCursor);
  };
  const previous = () => {
    if (cursors.length < 2) return;
    setCursors(cursors.slice(0, -1));
    onCursor?.(cursors[cursors.length - 2]);
  };
  const sortBy = (id: string) => {
    const nextSort: Sort | null =
      sort?.id !== id ? { id, desc: false } : sort.desc ? null : { id, desc: true };
    setCursors([null]);
    onSort?.(nextSort);
  };

  const specs = new Map(columns.map((c) => [c.id, c]));
  const visible = table.getVisibleLeafColumns();

  return (
    <div>
      <Group justify="flex-end" mb="xs">
        <Menu closeOnItemClick={false}>
          <Menu.Target>
            <Button variant="default" size="xs">
              Columns
            </Button>
          </Menu.Target>
          <Menu.Dropdown>
            {table.getAllLeafColumns().map((col) => (
              <Menu.Item key={col.id}>
                <Checkbox
                  label={specs.get(col.id)?.header ?? col.id}
                  checked={col.getIsVisible()}
                  onChange={(e) => col.toggleVisibility(e.currentTarget.checked)}
                />
              </Menu.Item>
            ))}
          </Menu.Dropdown>
        </Menu>
      </Group>
      <Table.ScrollContainer minWidth={0} type="native" tabIndex={0} role="region" aria-label={caption ?? label ?? "Table"}>
        <Table aria-busy={loading}>
          {caption ? <Table.Caption>{caption}</Table.Caption> : null}
          <Table.Thead>
            <Table.Tr>
              {visible.map((col) => {
                const spec = specs.get(col.id);
                const active = sort?.id === col.id;
                return (
                  <Table.Th
                    key={col.id}
                    style={cellStyle(spec)}
                    aria-sort={active ? (sort.desc ? "descending" : "ascending") : undefined}
                  >
                    {spec?.sortable && onSort ? (
                      <UnstyledButton onClick={() => sortBy(col.id)} fw={700} fz="sm">
                        {spec.header}
                        {active ? (sort.desc ? " ↓" : " ↑") : ""}
                      </UnstyledButton>
                    ) : (
                      spec?.header
                    )}
                  </Table.Th>
                );
              })}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {loading
              ? Array.from({ length: 5 }, (_, i) => (
                  <Table.Tr key={`skeleton-${i}`} data-testid="skeleton-row">
                    {visible.map((col) => (
                      <Table.Td key={col.id}>
                        <Skeleton height={16} />
                      </Table.Td>
                    ))}
                  </Table.Tr>
                ))
              : table.getRowModel().rows.map((row) => (
                  <Table.Tr key={row.id}>
                    {row.getVisibleCells().map((cell) => (
                      <Table.Td key={cell.id} style={cellStyle(specs.get(cell.column.id))}>
                        <table.FlexRender cell={cell} />
                      </Table.Td>
                    ))}
                  </Table.Tr>
                ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {!loading && data.length === 0 ? <StatusPage kind="empty" title={emptyTitle} /> : null}
      <Group justify="flex-end" mt="xs">
        <Button variant="default" size="xs" onClick={previous} disabled={cursors.length < 2 || loading}>
          Previous
        </Button>
        <Button variant="default" size="xs" onClick={next} disabled={nextCursor == null || loading}>
          Next
        </Button>
      </Group>
    </div>
  );
}

export default DataTable;
