import "../theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import AiBadge from "./AiBadge";
import AuthorityBadge from "./AuthorityBadge";
import ExtractionBadge from "./ExtractionBadge";
import LifecycleBadge from "./LifecycleBadge";

const wrap = (ui: React.ReactNode) => render(<MantineProvider>{ui}</MantineProvider>);

describe("badges", () => {
  it("shows the authority name", () => {
    wrap(<AuthorityBadge name="authoritative" rank={3} />);
    expect(screen.getByText("authoritative")).toBeTruthy();
  });

  it("shows the extraction texts and nothing for null", () => {
    const { container, rerender } = wrap(<ExtractionBadge state="passed" />);
    expect(screen.getByText("Extraction passed")).toBeTruthy();
    rerender(
      <MantineProvider>
        <ExtractionBadge state="degraded" />
      </MantineProvider>,
    );
    expect(screen.getByText("Extraction degraded")).toBeTruthy();
    rerender(
      <MantineProvider>
        <ExtractionBadge state="failed" />
      </MantineProvider>,
    );
    expect(screen.getByText("Extraction failed")).toBeTruthy();
    rerender(
      <MantineProvider>
        <ExtractionBadge state={null} />
      </MantineProvider>,
    );
    expect(container.querySelector(".mantine-Badge-root")).toBeNull();
    expect(screen.queryByText(/Extraction/)).toBeNull();
  });

  it("shows the AI badge text", () => {
    wrap(<AiBadge />);
    expect(screen.getByText("AI-generated, unverified")).toBeTruthy();
  });

  it("shows document and revision states", () => {
    wrap(
      <>
        <LifecycleBadge state="published" />
        <LifecycleBadge state="changes_requested" />
      </>,
    );
    expect(screen.getByText("Published")).toBeTruthy();
    expect(screen.getByText("Changes requested")).toBeTruthy();
  });
});
