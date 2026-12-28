import { NavLink } from "@mantine/core";
import { useEffect, useState, type KeyboardEvent } from "react";
import { NavLink as RouterLink, useLocation, useNavigate } from "react-router";
import type { NavEntry } from "../nav";

/** Long names wrap; they are never cut. */
const wrap = { body: { overflowWrap: "anywhere" } } as const;

/** The page is the entry's own route, a page below it, or one of its children. */
function holds(entry: NavEntry, pathname: string): boolean {
  if (entry.to) return pathname === entry.to || pathname.startsWith(`${entry.to}/`);
  return entry.children?.some((c) => holds(c, pathname)) ?? false;
}

function Branch({ entry }: { entry: NavEntry }) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const { to } = entry;
  const current = holds(entry, pathname);
  const [opened, setOpened] = useState(current);
  // Opens on the way in (a link, a bookmark); leaving does not close it.
  useEffect(() => {
    if (current) setOpened(true);
  }, [current]);
  const children = entry.children?.map((c) => <Entry key={c.key} entry={c} />);

  if (!to) {
    return (
      <NavLink
        component="button"
        type="button"
        label={entry.label}
        opened={opened}
        onChange={setOpened}
        // Mantine toggles on the key press of Space; without this Firefox also clicks on its release.
        onKeyUp={(e: KeyboardEvent) => {
          if (e.code === "Space") e.preventDefault();
        }}
        childrenOffset="sm"
        styles={wrap}
      >
        {children}
      </NavLink>
    );
  }
  return (
    <NavLink
      component={RouterLink}
      to={to}
      label={entry.label}
      opened={opened}
      // From another page the click goes to the entry and shows its children; on the page itself it toggles them.
      onChange={(next) => setOpened(pathname === to ? next : true)}
      // Mantine prevents the default of a click on an entry with children (it only toggles them): navigate here.
      // On the page itself a click must not navigate: that would drop the filters in the address.
      onClick={() => {
        if (pathname !== to) void navigate(to);
      }}
      childrenOffset="sm"
      styles={wrap}
    >
      {children}
    </NavLink>
  );
}

function Entry({ entry }: { entry: NavEntry }) {
  if (entry.href) {
    return <NavLink component="a" href={entry.href} label={entry.label} rel="noopener noreferrer" />;
  }
  if (entry.children?.length) return <Branch entry={entry} />;
  return <NavLink component={RouterLink} to={entry.to ?? "/"} label={entry.label} end={entry.to === "/"} styles={wrap} />;
}

export function NavList({ entries, label = "Main" }: { entries: NavEntry[]; label?: string }) {
  return (
    <nav aria-label={label}>
      {entries.map((e) => (
        <Entry key={e.key} entry={e} />
      ))}
    </nav>
  );
}
