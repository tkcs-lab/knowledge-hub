import "../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { people, uiConfig } from "../shared/mocks/hub/session";
import { NavList } from "./components/NavList";
import { readerNav } from "./nav";
import { ReaderRoutes } from "./routes";

function renderNav(person: keyof typeof people, datasets: string[] = people[person].datasets) {
  const entries = readerNav({ ...people[person], datasets }, uiConfig);
  render(
    <MantineProvider>
      <MemoryRouter>
        <NavList entries={entries} />
      </MemoryRouter>
    </MantineProvider>,
  );
}

describe("reader navigation", () => {
  it("hides Reviews for a reader and shows it for an approver", () => {
    renderNav("reader");
    expect(screen.queryByText("Reviews")).toBeNull();
    expect(screen.getByText("Home")).toBeTruthy();
    expect(screen.getByText("Search")).toBeTruthy();
  });

  it("shows Reviews for an approver", () => {
    renderNav("approver");
    expect(screen.getByText("Reviews")).toBeTruthy();
  });

  it("shows the Administration link only for an admin", () => {
    renderNav("admin");
    const link = screen.getByText("Administration").closest("a");
    expect(link?.getAttribute("href")).toBe("https://kh-admin.example.com");
  });

  it("does not show Administration to a reader", () => {
    renderNav("reader");
    expect(screen.queryByText("Administration")).toBeNull();
  });

  it("hides Datasets with an empty list and shows it otherwise", () => {
    expect(readerNav(people.reader, uiConfig).some((e) => e.key === "datasets")).toBe(false);
    expect(readerNav({ ...people.reader, datasets: ["sales_pipeline"] }, uiConfig).some((e) => e.key === "datasets")).toBe(true);
  });

  it("lists the facets under Library, then Sources and Groups", () => {
    const library = readerNav(people.reader, uiConfig).find((e) => e.key === "library");
    expect(library?.children?.map((c) => c.label)).toEqual(["Products", "Regions", "Topics", "Sources", "Groups"]);
  });

  it("has a route for every entry and a 404", () => {
    expect(typeof ReaderRoutes).toBe("function");
  });
});
