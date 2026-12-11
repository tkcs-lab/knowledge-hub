import { afterEach, describe, expect, it, vi } from "vitest";
import { installTrustedTypes, pdfjsScriptUrl } from "./trustedTypes";

type Options = { createHTML: (s: string) => string; createScript: (s: string) => string; createScriptURL: (s: string) => string };

describe("installTrustedTypes", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("creates a default policy that refuses markup, scripts and script URLs", () => {
    const createPolicy = vi.fn();
    vi.stubGlobal("trustedTypes", { createPolicy });
    installTrustedTypes();
    expect(createPolicy).toHaveBeenCalledTimes(1);
    const [name, options] = createPolicy.mock.calls[0] as [string, Options];
    expect(name).toBe("default");
    for (const fn of [options.createHTML, options.createScript, options.createScriptURL]) {
      expect(() => fn("<img src=x onerror=alert(1)>")).toThrow("Trusted Types: blocked");
    }
  });

  it("accepts CSS text without markup", () => {
    const createPolicy = vi.fn();
    vi.stubGlobal("trustedTypes", { createPolicy });
    installTrustedTypes();
    const [, options] = createPolicy.mock.calls[0] as [string, Options];
    const css = ":root{--mantine-color-body:#fff}";
    expect(options.createHTML(css)).toBe(css);
    expect(options.createHTML("plain text")).toBe("plain text");
  });

  it("refuses any HTML string containing <", () => {
    const createPolicy = vi.fn();
    vi.stubGlobal("trustedTypes", { createPolicy });
    installTrustedTypes();
    const [, options] = createPolicy.mock.calls[0] as [string, Options];
    for (const html of ["<img src=x onerror=alert(1)>", "<style>a{}</style>", "a < b"]) {
      expect(() => options.createHTML(html)).toThrow("Trusted Types: blocked");
    }
  });

  it("still refuses script and script URL strings without markup", () => {
    const createPolicy = vi.fn();
    vi.stubGlobal("trustedTypes", { createPolicy });
    installTrustedTypes();
    const [, options] = createPolicy.mock.calls[0] as [string, Options];
    expect(() => options.createScript("alert(1)")).toThrow("Trusted Types: blocked");
    expect(() => options.createScriptURL("/x.js")).toThrow("Trusted Types: blocked");
  });

  it("does nothing without window.trustedTypes", () => {
    vi.stubGlobal("trustedTypes", undefined);
    expect(() => installTrustedTypes()).not.toThrow();
  });

  it("survives an existing default policy", () => {
    vi.stubGlobal("trustedTypes", {
      createPolicy: () => {
        throw new TypeError("Policy with name default already exists");
      },
    });
    expect(() => installTrustedTypes()).not.toThrow();
  });

  it("pdfjs policy accepts only the exact worker URL of this origin", () => {
    const createPolicy = vi.fn((_name: string, o: Options) => o);
    vi.stubGlobal("trustedTypes", { createPolicy });
    const url = `${window.location.origin}/assets/pdf.worker.min-abc.mjs`;
    expect(pdfjsScriptUrl(url)).toBe(url);
    const [name, options] = createPolicy.mock.calls[0] as [string, Options];
    expect(name).toBe("pdfjs");
    expect(options.createScriptURL("/assets/pdf.worker.min-abc.mjs")).toBe(url);
    for (const bad of ["/assets/other.mjs", "https://evil.example/assets/pdf.worker.min-abc.mjs", `${url}?x=1`, "data:text/javascript,1"]) {
      expect(() => options.createScriptURL(bad)).toThrow("Trusted Types: blocked");
    }
  });
});
