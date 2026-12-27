import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TextFigures } from "./TextFigures";

function show(metrics: unknown) {
  return render(
    <MantineProvider>
      <TextFigures metrics={metrics} />
    </MantineProvider>,
  );
}

const c = (r: number, p: number) => ({ replacement_chars: r, private_use_chars: p });

describe("TextFigures", () => {
  it("shows the table and the pages for counts", () => {
    show({
      text_integrity: {
        by_text: { markdown: c(2, 180), chunks: c(2, 180), embedded: c(0, 0) },
        unreadable_page_count: 5,
        unreadable_pages: [3, 12, 14],
      },
      converter_document_chars: c(1, 7),
    });
    expect(screen.getByRole("table", { name: "Unreadable characters" })).toBeTruthy();
    for (const l of ["Markdown", "Search chunks", "Indexed text", "Converter document"]) {
      expect(screen.getByText(l)).toBeTruthy();
    }
    expect(screen.getAllByText("180")).toHaveLength(2);
    expect(screen.getByText("Pages with unreadable characters: 3, 12, 14 and 2 more")).toBeTruthy();
    expect(screen.queryByText(/Repaired/)).toBeNull();
  });

  it("shows the Repaired line for repairs", () => {
    show({ text_repair: { symbols: 4, hyphens: 1, soft_hyphens: 2 } });
    expect(screen.getByText("Repaired: 4 symbols, 3 hyphens")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it.each([
    ["clean", { text_integrity: { by_text: { markdown: c(0, 0), chunks: c(0, 0), embedded: c(0, 0) }, unreadable_pages: [] }, text_repair: { symbols: 0, hyphens: 0, soft_hyphens: 0 } }],
    ["missing", undefined],
    ["null", null],
    ["a string", "x"],
    ["malformed", { text_integrity: { by_text: "x", unreadable_pages: "y" }, text_repair: [1], converter_document_chars: 5 }],
  ])("shows nothing for %s metrics", (_n, metrics) => {
    const { container } = show(metrics);
    expect(container.querySelector("table")).toBeNull();
    expect(container.querySelector("p")).toBeNull();
    expect(container.textContent).not.toMatch(/Repaired|Pages with/);
  });
});
