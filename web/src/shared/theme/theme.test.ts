import { describe, expect, it, vi } from "vitest";
import { buildTheme, contrastRatio, contrastText, defaultUiConfig, getStyleNonce, shades } from "./theme";

describe("theme", () => {
  it("builds ten shades with the colour at index 6", () => {
    const s = shades("#285B86");
    expect(s).toHaveLength(10);
    expect(s[6]).toBe("#285b86");
    expect(new Set(s).size).toBe(10);
  });

  it("picks white on dark and near-black on light colours", () => {
    expect(contrastText("#285B86")).toBe("#ffffff");
    expect(contrastText("#FFE066")).toBe("#111111");
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 0);
  });

  it("warns below 4.5:1", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    contrastText("#777777");
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });

  it("uses the system stack and the configured font", () => {
    expect(buildTheme(defaultUiConfig).fontFamily).toContain("system-ui");
    expect(buildTheme({ ...defaultUiConfig, font_family: "Source Sans 3" }).fontFamily).toMatch(/^"Source Sans 3", /);
  });

  it("reads the style nonce from the meta tag", () => {
    document.head.insertAdjacentElement("beforeend", Object.assign(document.createElement("meta"), { name: "kh-style-nonce", content: "abc" }));
    expect(getStyleNonce()).toBe("abc");
  });
});
