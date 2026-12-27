import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { components } from "../../shared/api/schema";
import { ProcessingTab } from "./ProcessingTab";

type Rendition = components["schemas"]["RenditionSummary"];

function show(rendition: Rendition | null) {
  return render(
    <MantineProvider>
      <ProcessingTab rendition={rendition} />
    </MantineProvider>,
  );
}

const rendition = (quality: unknown): Rendition => ({
  id: "r1",
  state: "passed",
  created_at: "2026-01-02T03:04:05Z",
  accepted_by: null,
  quality,
  versions: { converter: "1.2" },
}) as Rendition;

describe("ProcessingTab", () => {
  it("shows the state, the repair figures and the converter versions", () => {
    show(
      rendition({
        metrics: {
          text_repair: { symbols: 4, hyphens: 1, soft_hyphens: 2 },
          text_integrity: {
            by_text: {
              markdown: { replacement_chars: 2, private_use_chars: 180 },
              chunks: { replacement_chars: 2, private_use_chars: 180 },
              embedded: { replacement_chars: 0, private_use_chars: 0 },
            },
            unreadable_pages: [3],
          },
        },
      }),
    );
    expect(screen.getByText("Passed")).toBeTruthy();
    expect(screen.getByText("Repaired: 4 symbols, 3 hyphens")).toBeTruthy();
    expect(screen.getByRole("table", { name: "Unreadable characters" })).toBeTruthy();
    expect(screen.getByRole("table", { name: "Converter versions" })).toBeTruthy();
  });

  it("shows no figures for a rendition without metrics", () => {
    show(rendition(null));
    expect(screen.queryByText(/Repaired/)).toBeNull();
    expect(screen.queryByRole("table", { name: "Unreadable characters" })).toBeNull();
  });

  it("says so when there is no rendition", () => {
    show(null);
    expect(screen.getByText("This document has no processed original.")).toBeTruthy();
  });
});
