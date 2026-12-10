import "../../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { fireEvent, render, screen, within } from "@testing-library/react";

import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { describe, expect, it } from "vitest";
import { facetsAnswer } from "../../shared/mocks/hub/catalog";
import FacetTree, { buildFacetNodes } from "./FacetTree";

function Where() {
  return <div data-testid="where">{useLocation().pathname}</div>;
}

describe("FacetTree", () => {
  it("has one root per facet, then Sources and Groups", () => {
    const labels = buildFacetNodes(facetsAnswer()).map((n) => n.label);
    expect(labels).toEqual(["Products", "Regions", "Topics", "Sources", "Groups"]);
  });

  it("shows counts in brackets and navigates to the Library route", async () => {
    render(
      <MantineProvider>
        <MemoryRouter>
          <Routes>
            <Route path="*" element={<><FacetTree facets={facetsAnswer()} /><Where /></>} />
          </Routes>
        </MemoryRouter>
      </MantineProvider>,
    );
    const tree = screen.getByRole("navigation", { name: "Library facets" });
    click(within(tree).getByText(/Products/));
    click(await within(tree).findByText(/^ember \(\d+\)$/));
    expect(screen.getByTestId("where").textContent).toBe("/library/product:/ember");
    click(within(tree).getByText(/Groups/));
    click(await within(tree).findByText(/^hr \(\d+\)$/));
    expect(screen.getByTestId("where").textContent).toBe("/library/group/hr");
  });
});

const click = (el: Element) => fireEvent.click(el);
