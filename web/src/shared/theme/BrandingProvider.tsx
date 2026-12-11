import { localStorageColorSchemeManager, MantineProvider } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useMemo, type ReactNode } from "react";
import { staleTime } from "../api/queries";
import { buildTheme, cssVariablesResolver, defaultUiConfig, getStyleNonce, themeStorageKey, type UiConfig } from "./theme";

const BrandingContext = createContext<UiConfig>(defaultUiConfig);

/** The branding and facets of the ui config (defaults while it loads). */
export function useBranding(): UiConfig {
  return useContext(BrandingContext);
}

interface Props {
  /** Fetches the ui config; the hub and the panel have different routes. */
  loadConfig?: () => Promise<UiConfig>;
  /** A ready config (tests); no request is made. */
  config?: UiConfig;
  queryKey?: readonly unknown[];
  children: ReactNode;
}

const schemeManager = localStorageColorSchemeManager({ key: themeStorageKey });

function Branded({ ui, children }: { ui: UiConfig; children: ReactNode }) {
  const theme = useMemo(() => buildTheme(ui), [ui]);

  useEffect(() => {
    if (!ui.font_url || !ui.font_family) return;
    const family = ui.font_family.replace(/[^A-Za-z0-9 -]/g, "");
    const style = document.createElement("style");
    const nonce = getStyleNonce();
    if (nonce) style.setAttribute("nonce", nonce);
    style.textContent = `@font-face{font-family:"${family}";src:url("${encodeURI(ui.font_url)}") format("woff2");font-display:swap}`;
    document.head.append(style);
    return () => style.remove();
  }, [ui.font_url, ui.font_family]);

  useEffect(() => {
    document.title = ui.name;
  }, [ui.name]);

  return (
    <BrandingContext.Provider value={ui}>
      <MantineProvider
        theme={theme}
        getStyleNonce={getStyleNonce}
        cssVariablesResolver={cssVariablesResolver}
        colorSchemeManager={schemeManager}
        defaultColorScheme={ui.default_theme}
      >
        {children}
      </MantineProvider>
    </BrandingContext.Provider>
  );
}

function Remote({ loadConfig, queryKey, children }: Required<Pick<Props, "loadConfig" | "queryKey">> & { children: ReactNode }) {
  const query = useQuery({ queryKey, queryFn: loadConfig, staleTime: staleTime.config });
  return <Branded ui={query.data ?? defaultUiConfig}>{children}</Branded>;
}

export function BrandingProvider({ loadConfig, config, queryKey = ["ui-config"], children }: Props) {
  if (config) return <Branded ui={config}>{children}</Branded>;
  if (loadConfig) return <Remote loadConfig={loadConfig} queryKey={queryKey}>{children}</Remote>;
  return <Branded ui={defaultUiConfig}>{children}</Branded>;
}
