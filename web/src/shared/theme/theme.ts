import {
  Badge,
  createTheme,
  keys,
  type CSSVariablesResolver,
  type MantineColorsTuple,
  type MantineThemeOverride,
} from "@mantine/core";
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
    // The WCAG crossover: white text is better than black on a background only below this luminance.
    luminanceThreshold: 0.179,
    fontFamily: fontFamilyOf(config),
    // Mantine cuts a badge that has too little room to "Conf…", and a table column then shrinks to its header.
    // A label that keeps its width makes the column (or the wrapping row) as wide as the text.
    components: { Badge: Badge.extend({ styles: { label: { overflow: "visible" } } }) },
    other: {
      onPrimary: contrastText(config.primary_color),
      onSecondary: contrastText(config.secondary_color),
    },
  });
}

/** `hex` mixed towards black until its contrast on `background` is at least `ratio`. */
function darkenUntil(hex: string, background: string, ratio: number): string {
  let out = hex;
  for (let t = 0; t <= 1 && contrastRatio(out, background) < ratio; t += 0.05) out = toHex(mix(parse(hex), [0, 0, 0], t));
  return out;
}

/**
 * WCAG 2.2 AA (3.20), centrally: Mantine's defaults for dimmed text, the anchor of the dark scheme and the
 * text of light variants (badges, alerts; shade 9 on shade 1 is 2.7:1 to 3.8:1 for most colours) fall below
 * 4.5:1. Dimmed text is a darker gray in the light scheme and a lighter one in the dark scheme, the dark
 * anchor is a light shade of the primary colour, and light-variant text is darkened until it has 5:1 on its
 * background.
 */
export const cssVariablesResolver: CSSVariablesResolver = (theme) => {
  const light: Record<string, string> = { "--mantine-color-dimmed": "var(--mantine-color-gray-8)" };
  const dark: Record<string, string> = {
    "--mantine-color-dimmed": "var(--mantine-color-dark-1)",
    "--mantine-color-anchor": `var(--mantine-color-${theme.primaryColor}-2)`,
  };
  for (const name of keys(theme.colors)) {
    const shades = theme.colors[name];
    if (!Array.isArray(shades) || !shades[1] || !shades[9]) continue;
    light[`--mantine-color-${name}-light-color`] = darkenUntil(shades[9], shades[1], 5);
  }
  return { variables: {}, light, dark };
};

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
