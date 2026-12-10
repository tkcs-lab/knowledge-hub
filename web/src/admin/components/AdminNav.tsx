import { NavLink } from "@mantine/core";
import { NavLink as RouterLink } from "react-router";
import { adminNav } from "../nav";

export function AdminNav() {
  return (
    <nav aria-label="Administration">
      {adminNav.map((e) => (
        <NavLink key={e.key} component={RouterLink} to={e.to} label={e.label} end={e.to === "/"} />
      ))}
    </nav>
  );
}
