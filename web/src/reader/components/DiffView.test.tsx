import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import DiffView, { type DiffLine } from "./DiffView";

const wrap = (lines: DiffLine[]) =>
  render(
    <MantineProvider>
      <DiffView lines={lines} />
    </MantineProvider>,
  );

describe("DiffView", () => {
  it("shows an <img onerror> line as text", () => {
    const { container } = wrap([{ kind: "add", text: "<img src=x onerror=alert(1)>" }]);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeTruthy();
  });

  it("highlights the U+XXXX markers", () => {
    const { container } = wrap([{ kind: "del", text: "a⟨U+202E⟩b" }]);
    const marks = container.querySelectorAll("mark[data-marker]");
    expect(marks).toHaveLength(1);
    expect(marks[0].textContent).toBe("⟨U+202E⟩");
  });

  it("marks the kinds and pages at 100 lines", () => {
    const lines: DiffLine[] = [{ kind: "hunk", text: "@@ -1 +1 @@" }];
    for (let i = 0; i < 150; i++) lines.push({ kind: "context", text: `line ${i}` });
    const { container } = wrap(lines);
    expect(container.querySelector('tr[data-kind="hunk"]')).toBeTruthy();
    expect(container.querySelectorAll("tr")).toHaveLength(100);
    fireEvent.click(screen.getByText("Show more"));
    expect(container.querySelectorAll("tr")).toHaveLength(151);
    expect(screen.queryByText("Show more")).toBeNull();
  });
});
