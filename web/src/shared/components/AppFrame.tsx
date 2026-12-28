import { AppShell, Burger, Group, Menu, Text, UnstyledButton, useMantineColorScheme } from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { IconUserCircle } from "@tabler/icons-react";
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useLocation } from "react-router";
import { useBranding } from "../theme/BrandingProvider";
import type { ThemeChoice } from "../theme/theme";
import { Simulated } from "./Simulated";

interface Props {
  /** The header search box. */
  search?: ReactNode;
  /** The navigation (left sidebar). */
  navbar?: ReactNode;
  children: ReactNode;
}

const hidden: CSSProperties = {
  position: "absolute",
  width: 1,
  height: 1,
  overflow: "hidden",
  clip: "rect(0 0 0 0)",
  whiteSpace: "nowrap",
};
const shown: CSSProperties = {
  position: "fixed",
  top: 8,
  left: 8,
  zIndex: 1000,
  padding: "8px 12px",
  background: "var(--mantine-color-body)",
  color: "var(--mantine-color-text)",
  border: "2px solid var(--mantine-color-brand-6)",
  borderRadius: 4,
};

function SkipLink() {
  const [focused, setFocused] = useState(false);
  return (
    <a
      href="#main-content"
      style={focused ? shown : hidden}
      onFocus={() => setFocused(true)}
      onBlur={() => setFocused(false)}
    >
      Skip to content
    </a>
  );
}

const choices: { value: ThemeChoice; label: string }[] = [
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
  { value: "auto", label: "Auto" },
];

function ProfileMenu() {
  const { colorScheme, setColorScheme } = useMantineColorScheme();
  const logout = useRef<HTMLFormElement>(null);
  return (
    <>
      <Menu position="bottom-end" withinPortal>
        <Menu.Target>
          <UnstyledButton aria-label="Profile menu" aria-haspopup="menu">
            <IconUserCircle aria-hidden="true" />
          </UnstyledButton>
        </Menu.Target>
        <Menu.Dropdown>
          <Menu.Label>Theme</Menu.Label>
          {choices.map((c) => (
            <Menu.Item
              key={c.value}
              role="menuitemradio"
              aria-checked={colorScheme === c.value}
              fw={colorScheme === c.value ? 700 : undefined}
              onClick={() => setColorScheme(c.value)}
            >
              {c.label}
            </Menu.Item>
          ))}
          <Menu.Divider />
          <Menu.Item component="a" href="/assets/licenses.txt" target="_blank" rel="noopener noreferrer">
            Open-source licences
          </Menu.Item>
          <Menu.Item onClick={() => logout.current?.requestSubmit()}>Sign out</Menu.Item>
        </Menu.Dropdown>
      </Menu>
      <form ref={logout} method="post" action="/auth/logout" hidden />
    </>
  );
}

export function AppFrame({ search, navbar, children }: Props) {
  const brand = useBranding();
  const [opened, { toggle, close }] = useDisclosure(false);
  const { pathname } = useLocation();
  const main = useRef<HTMLElement>(null);

  useEffect(() => {
    close();
    const h1 = main.current?.querySelector("h1");
    if (h1) {
      h1.setAttribute("tabindex", "-1");
      h1.focus({ preventScroll: false });
    }
  }, [pathname]);

  return (
    <AppShell
      header={{ height: 60 }}
      navbar={navbar ? { width: 260, breakpoint: "sm", collapsed: { mobile: !opened } } : undefined}
      padding="md"
    >
      <SkipLink />
      <AppShell.Header>
        <Group h="100%" px="md" wrap="nowrap" justify="space-between">
          <Group wrap="nowrap" gap="sm">
            {navbar ? <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" aria-label="Navigation" /> : null}
            {brand.logo_url ? <img src={brand.logo_url} alt="" height={32} /> : null}
            <Text fw={700}>{brand.name}</Text>
          </Group>
          <Group gap="sm" wrap="nowrap" style={{ flex: 1 }} justify="center">
            {search}
          </Group>
          <Group gap="sm" wrap="nowrap">
            <Simulated />
            <ProfileMenu />
          </Group>
        </Group>
      </AppShell.Header>
      {navbar ? <AppShell.Navbar p="md" style={{ overflowY: "auto" }}>{navbar}</AppShell.Navbar> : null}
      <AppShell.Main id="main-content" ref={main}>
        {children}
      </AppShell.Main>
    </AppShell>
  );
}

export default AppFrame;
