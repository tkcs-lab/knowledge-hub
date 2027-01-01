import { MantineProvider } from "@mantine/core";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import "../../shared/theme/jsdomPolyfills";
import { Assessment, PROVISIONAL_WORDS } from "./Assessment";

function show(props: React.ComponentProps<typeof Assessment>) {
  return render(
    <MantineProvider>
      <MemoryRouter>
        <Assessment {...props} />
      </MemoryRouter>
    </MantineProvider>,
  );
}

describe("Assessment", () => {
  it.each([
    ["not_assessed", "Not assessed"],
    ["clear", "No problem found by the checks"],
    ["uncertain", "Uncertain"],
    ["failed", "Failed"],
  ] as const)("says %s in its own words", (state, words) => {
    show({ assessment: state });
    expect(screen.getByText(words)).toBeTruthy();
    expect(screen.queryByText("Verified")).toBeNull();
  });

  it("a clear text is not called verified", () => {
    show({ assessment: "clear" });
    expect(screen.getByText("The checks found nothing. No person has verified this text.")).toBeTruthy();
  });

  it("shows nothing for an item that is not converted", () => {
    show({ assessment: null });
    expect(screen.queryByLabelText("Assessment")).toBeNull();
    expect(screen.queryByText("Not assessed")).toBeNull();
  });

  it("gives the reasons in plain words and the pages with links to the original", () => {
    show({
      assessment: "uncertain",
      reasons: ["incomplete_checks", "header_unknown"],
      findings: [{ page: 4 }, { page: 2 }, { page: 4 }, { page: null }],
      documentId: "doc-1",
    });
    expect(screen.getByText("some checks could not run")).toBeTruthy();
    expect(screen.getByText("the table has no recognized column headings")).toBeTruthy();
    const links = screen.getAllByRole("link");
    expect(links.map((l) => l.textContent)).toEqual(["page 2", "page 4"]);
    expect(links[0]?.getAttribute("href")).toBe("/doc/doc-1#page=2");
  });

  it("names the provisional state, also when the text is not assessed", () => {
    show({ assessment: "not_assessed", provisional: true });
    expect(screen.getByText(PROVISIONAL_WORDS)).toBeTruthy();
    expect(PROVISIONAL_WORDS).toBe("Provisional: the second reading that the policy asks for is not accepted yet");
  });

  it("does not name a state that is not provisional", () => {
    show({ assessment: "uncertain", provisional: false });
    expect(screen.queryByText(/Provisional/)).toBeNull();
  });

  it("shows a reason code from the server as text, never as markup", () => {
    const { container } = show({ assessment: "uncertain", reasons: ["<img src=x onerror=alert(1)>"] });
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("<img src=x onerror=alert(1)>");
  });
});
