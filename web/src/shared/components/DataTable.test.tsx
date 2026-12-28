import "../theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import DataTable, { type DataColumn } from "./DataTable";

interface Row {
  id: string;
  title: string;
}
const columns: DataColumn<Row>[] = [
  { id: "title", header: "Title", cell: (r) => r.title, sortable: true },
  { id: "id", header: "Id", cell: (r) => r.id },
];

function renderTable(props: Partial<React.ComponentProps<typeof DataTable<Row>>> = {}) {
  return render(
    <MantineProvider>
      <DataTable<Row> columns={columns} data={[{ id: "1", title: "First" }]} {...props} />
    </MantineProvider>,
  );
}

describe("DataTable", () => {
  it("Next uses next_cursor and Previous goes back to the earlier cursor", () => {
    const onCursor = vi.fn();
    renderTable({ nextCursor: "c2", onCursor });
    expect((screen.getByText("Previous") as HTMLButtonElement).closest("button")?.disabled).toBe(true);
    fireEvent.click(screen.getByText("Next"));
    expect(onCursor).toHaveBeenLastCalledWith("c2");
    fireEvent.click(screen.getByText("Previous"));
    expect(onCursor).toHaveBeenLastCalledWith(null);
  });

  it("disables Next on the last page", () => {
    renderTable({ nextCursor: null });
    expect(screen.getByText("Next").closest("button")?.disabled).toBe(true);
  });

  it("shows the empty state", () => {
    renderTable({ data: [], emptyTitle: "No documents yet." });
    expect(screen.getByText("No documents yet.")).toBeTruthy();
  });

  it("is aria-busy with skeleton rows while loading", () => {
    renderTable({ loading: true });
    expect(screen.getByRole("table").getAttribute("aria-busy")).toBe("true");
    expect(screen.getAllByTestId("skeleton-row").length).toBeGreaterThan(0);
  });

  it("sorts through onSort and hides a column from the menu", async () => {
    const onSort = vi.fn();
    renderTable({ onSort });
    fireEvent.click(screen.getByText("Title"));
    expect(onSort).toHaveBeenCalledWith({ id: "title", desc: false });
    fireEvent.click(screen.getByText("Columns"));
    fireEvent.click(await screen.findByLabelText("Id"));
    expect(screen.queryByText("Id", { selector: "th" })).toBeNull();
  });

  it("scrolls inside a named region and keeps a nowrap column on one line", () => {
    const [title, id] = columns as [DataColumn<Row>, DataColumn<Row>];
    renderTable({ caption: "Things", columns: [title, { ...id, nowrap: true, minWidth: 90 }] });
    expect(screen.getByRole("region", { name: "Things" }).contains(screen.getByRole("table"))).toBe(true);
    expect(screen.getByRole("columnheader", { name: "Id" }).style.whiteSpace).toBe("nowrap");
    expect(screen.getByRole("cell", { name: "1" }).style.minWidth).toBe("90px");
    expect(screen.getByRole("cell", { name: "First" }).style.whiteSpace).toBe("");
  });
});
