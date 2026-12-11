import { NavLink } from "@mantine/core";
import { NavLink as RouterLink, useNavigate } from "react-router";
import type { NavEntry } from "../nav";

function Entry({ entry }: { entry: NavEntry }) {
  const navigate = useNavigate();
  if (entry.href) {
    return <NavLink component="a" href={entry.href} label={entry.label} rel="noopener noreferrer" />;
  }
  return (
    <NavLink
      component={RouterLink}
      to={entry.to ?? "/"}
      label={entry.label}
      end={entry.to === "/"}
      // Mantine prevents the default of a click on an entry with children (it only toggles them): navigate here.
      onClick={entry.children?.length ? () => void navigate(entry.to ?? "/") : undefined}
    >
      {entry.children?.map((c) => <Entry key={c.key} entry={c} />)}
    </NavLink>
  );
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
