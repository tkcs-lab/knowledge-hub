import type { components } from "../shared/api/schema";
import type { UiConfig } from "../shared/theme/theme";

type Me = components["schemas"]["Me"];

export interface NavEntry {
  key: string;
  label: string;
  /** Application route. */
  to?: string;
  /** External link (Administration). */
  href?: string;
  children?: NavEntry[];
  /** A count badge the navigation list shows next to the label (`reviews`: the pending count, ReviewBadge). */
  badge?: "reviews";
}

/** The reader navigation of 3.3 for one person. */
export function readerNav(me: Me, config: Pick<UiConfig, "facets">): NavEntry[] {
  const library: NavEntry = {
    key: "library",
    label: "Library",
    to: "/library",
    children: [
      ...config.facets.map((f) => ({
        key: `facet:${f.prefix}`,
        label: f.title,
        to: `/library/${f.prefix}`,
      })),
      { key: "sources", label: "Sources", to: "/library/source" },
      { key: "groups", label: "Groups", to: "/library/group" },
    ],
  };
  const entries: NavEntry[] = [
    { key: "home", label: "Home", to: "/" },
    library,
    { key: "search", label: "Search", to: "/search" },
  ];
  if (me.datasets.length > 0) entries.push({ key: "datasets", label: "Datasets", to: "/datasets" });
  if (me.approver_groups.length > 0) entries.push({ key: "reviews", label: "Reviews", to: "/reviews", badge: "reviews" });
  if (me.admin && me.admin_url) entries.push({ key: "admin", label: "Administration", href: me.admin_url });
  return entries;
}
