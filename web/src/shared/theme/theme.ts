import { createTheme, type MantineColorsTuple, type MantineThemeOverride } from "@mantine/core";
import type { components } from "../api/schema";

export type UiConfig = components["schemas"]["UiConfigAnswer"];

export const defaultUiConfig: UiConfig = {
  name: "Knowledge Hub",
  short_name: "Knowledge Hub",
  primary_color: "#285B86",
  secondary_color: "#176958",
  default_theme: "auto",
  welcome_title: "",
  welcome_text: "",
  logo_url: null,
  icon_url: null,
  favicon_url: null,
  font_family: "",
  font_url: null,
  facets: [],
};

export const systemFontStack =
  'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", sans-serif';

type Rgb = [number, number, number];

function parse(hex: string): Rgb {
  const m = /^#([0-9a-f]{6})$/i.exec(hex);
  const v = m?.[1] ?? "000000";
  return [parseInt(v.slice(0, 2), 16), parseInt(v.slice(2, 4), 16), parseInt(v.slice(4, 6), 16)];
}

function toHex(rgb: Rgb): string {
  return "#" + rgb.map((c) => Math.round(c).toString(16).padStart(2, "0")).join("");
}

function mix(a: Rgb, b: Rgb, t: number): Rgb {
  return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
}

/** Ten shades from a hex colour: index 6 is the colour itself, lighter below, darker above. */
export function shades(hex: string): MantineColorsTuple {
  const base = parse(hex);
  const out: string[] = [];
  for (let i = 0; i < 10; i++) {
    if (i <= 6) out.push(i === 6 ? toHex(base) : toHex(mix([255, 255, 255], base, 0.08 + 0.92 * (i / 6))));
    else out.push(toHex(mix(base, [0, 0, 0], ((i - 6) / 3) * 0.55)));
  }
  return out as unknown as MantineColorsTuple;
}

function luminance(hex: string): number {
  const [r, g, b] = parse(hex).map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  }) as Rgb;
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast ratio of two hex colours. */
export function contrastRatio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

const LIGHT_TEXT = "#ffffff";
const DARK_TEXT = "#111111";

/** White or near-black text, whichever has the higher contrast on `background`; warns below 4.5:1. */
export function contrastText(background: string): string {
  const light = contrastRatio(background, LIGHT_TEXT);
  const dark = contrastRatio(background, DARK_TEXT);
  const best = Math.max(light, dark);
  if (best < 4.5) console.warn(`Colour ${background} has a contrast of only ${best.toFixed(2)}:1 (below 4.5:1)`);
  return light >= dark ? LIGHT_TEXT : DARK_TEXT;
}

export function fontFamilyOf(config: Pick<UiConfig, "font_family">): string {
  const family = config.font_family.replace(/[^A-Za-z0-9 -]/g, "").trim();
  return family ? `"${family}", ${systemFontStack}` : systemFontStack;
}

export function buildTheme(config: UiConfig): MantineThemeOverride {
  return createTheme({
    colors: { brand: shades(config.primary_color), accent: shades(config.secondary_color) },
    primaryColor: "brand",
    primaryShade: 6,
    autoContrast: true,
    fontFamily: fontFamilyOf(config),
    other: {
      onPrimary: contrastText(config.primary_color),
      onSecondary: contrastText(config.secondary_color),
    },
  });
}

/** The CSP nonce the server wrote into `<meta name="kh-style-nonce">`. */
export function getStyleNonce(): string {
  if (typeof document === "undefined") return "";
  return document.querySelector('meta[name="kh-style-nonce"]')?.getAttribute("content") ?? "";
}

export type ThemeChoice = "light" | "dark" | "auto";
export const themeStorageKey = "kh-theme";

export function storedTheme(): ThemeChoice | null {
  try {
    const v = localStorage.getItem(themeStorageKey);
    return v === "light" || v === "dark" || v === "auto" ? v : null;
  } catch {
    return null;
  }
}
