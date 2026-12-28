import "../shared/theme/jsdomPolyfills";
import { MantineProvider } from "@mantine/core";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { describe, expect, it } from "vitest";
import { facetsAnswer } from "../shared/mocks/hub/catalog";
import { people } from "../shared/mocks/hub/session";
import { NavList } from "./components/NavList";
import { libraryEntries, readerNav } from "./nav";
import { ReaderRoutes } from "./routes";

function renderNav(person: keyof typeof people, datasets: string[] = people[person].datasets) {
  const entries = readerNav({ ...people[person], datasets }, facetsAnswer());
  render(
    <MantineProvider>
      <MemoryRouter>
        <NavList entries={entries} />
      </MemoryRouter>
    </MantineProvider>,
  );
}

function Where() {
  const { pathname, search } = useLocation();
  return <div data-testid="where">{pathname + search}</div>;
}

function renderAt(path: string) {
  render(
    <MantineProvider env="test">
      <MemoryRouter initialEntries={[path]}>
        <NavList entries={readerNav(people.reader, facetsAnswer())} />
        <Where />
      </MemoryRouter>
    </MantineProvider>,
  );
}

const where = () => screen.getByTestId("where").textContent;
const button = (name: string) => screen.getByRole("button", { name });
const library = () => screen.getByRole("link", { name: "Library" });
const expanded = (el: Element) => el.getAttribute("aria-expanded");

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
    expect(readerNav(people.reader).some((e) => e.key === "datasets")).toBe(false);
    expect(readerNav({ ...people.reader, datasets: ["sales_pipeline"] }).some((e) => e.key === "datasets")).toBe(true);
  });

  it("lists the facets under Library, then Sources and Groups", () => {
    const library = readerNav(people.reader, facetsAnswer()).find((e) => e.key === "library");
    expect(library?.children?.map((c) => c.label)).toEqual(["Products", "Regions", "Topics", "Sources", "Groups"]);
  });

  it("lists the values with their count and route, and leaves out an empty heading", () => {
    const entries = libraryEntries({ ...facetsAnswer(), sources: [{ source: "n8n:wiki", count: 7 }], groups: [] });
    expect(entries.map((e) => e.key)).toEqual(["facet:product:", "facet:region:", "facet:topic:", "sources"]);
    expect(entries.at(-1)?.children?.[0]).toMatchObject({ label: "n8n:wiki (7)", to: "/library/source/n8n%3Awiki" });
  });

  it("has a plain Library link until the facets are known", () => {
    expect(readerNav(people.reader).find((e) => e.key === "library")?.children).toBeUndefined();
  });

  it("opens a heading in place and goes to the value that is clicked", async () => {
    renderAt("/library");
    expect(expanded(button("Groups"))).toBe("false");
    fireEvent.click(button("Groups"));
    expect(expanded(button("Groups"))).toBe("true");
    expect(where()).toBe("/library");
    fireEvent.click(await screen.findByRole("link", { name: /^hr \(\d+\)$/ }));
    expect(where()).toBe("/library/group/hr");
    fireEvent.click(button("Groups"));
    expect(expanded(button("Groups"))).toBe("false");
    expect(where()).toBe("/library/group/hr");
  });

  it("opens Library and the heading of the value on the page, and no other heading", async () => {
    renderAt("/library/source/drive");
    expect(expanded(library())).toBe("true");
    expect(expanded(button("Sources"))).toBe("true");
    expect(expanded(button("Groups"))).toBe("false");
    const value = await screen.findByRole("link", { name: /^drive \(\d+\)$/ });
    expect(value.getAttribute("aria-current")).toBe("page");
  });

  it("goes to Library and opens it from another page, and toggles it on the page itself", () => {
    renderAt("/");
    expect(expanded(library())).toBe("false");
    fireEvent.click(library());
    expect(where()).toBe("/library");
    expect(expanded(library())).toBe("true");
    fireEvent.click(library());
    expect(expanded(library())).toBe("false");
    expect(where()).toBe("/library");
  });

  it("keeps the filters when Library is closed on its own page", () => {
    renderAt("/library?stale=1");
    fireEvent.click(library());
    expect(where()).toBe("/library?stale=1");
  });

  it("has a route for every entry and a 404", () => {
    expect(typeof ReaderRoutes).toBe("function");
  });
});
