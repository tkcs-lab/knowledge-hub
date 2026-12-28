import type { components } from "../shared/api/schema";

type Me = components["schemas"]["Me"];

export interface NavEntry {
  key: string;
  label: string;
  /** Application route. An entry with children and no route is a heading: a click only opens or closes it. */
  to?: string;
  /** External link (Administration). */
  href?: string;
  children?: NavEntry[];
  /** A count badge the navigation list shows next to the label (`reviews`: the pending count, ReviewBadge). */
  badge?: "reviews";
}

type Facets = components["schemas"]["FacetsAnswer"];

/** The Library route of a facet value: `/library/<prefix>/<label>`. */
export const facetPath = (prefix: string, label: string) => `/library/${prefix}/${encodeURIComponent(label)}`;

const heading = (key: string, label: string, values: { label: string; count: number; to: string }[]): NavEntry => ({
  key,
  label,
  children: values.map((v) => ({ key: v.to, label: `${v.label} (${v.count})`, to: v.to })),
});

/** The headings under Library: one per `ui.facets` entry, then Sources and Groups; a heading without values is left out. */
export function libraryEntries(facets: Facets): NavEntry[] {
  return [
    ...facets.facets.map((f) =>
      heading(`facet:${f.prefix}`, f.title, f.values.map((v) => ({ ...v, to: facetPath(f.prefix, v.label) }))),
    ),
    heading(
      "sources",
      "Sources",
      facets.sources.map((s) => ({ label: s.source, count: s.count, to: `/library/source/${encodeURIComponent(s.source)}` })),
    ),
    heading(
      "groups",
      "Groups",
      facets.groups.map((g) => ({ label: g.group, count: g.count, to: `/library/group/${encodeURIComponent(g.group)}` })),
    ),
  ].filter((h) => h.children?.length);
}

/** The reader navigation of 3.3 for one person; Library is a plain link until the facets are known. */
export function readerNav(me: Me, facets?: Facets): NavEntry[] {
  const entries: NavEntry[] = [
    { key: "home", label: "Home", to: "/" },
    { key: "library", label: "Library", to: "/library", children: facets ? libraryEntries(facets) : undefined },
    { key: "search", label: "Search", to: "/search" },
  ];
  if (me.datasets.length > 0) entries.push({ key: "datasets", label: "Datasets", to: "/datasets" });
  if (me.approver_groups.length > 0) entries.push({ key: "reviews", label: "Reviews", to: "/reviews", badge: "reviews" });
  if (me.admin && me.admin_url) entries.push({ key: "admin", label: "Administration", href: me.admin_url });
  return entries;
}
