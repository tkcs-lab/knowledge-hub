import { afterEach, describe, expect, it, vi } from "vitest";
import { installTrustedTypes } from "./trustedTypes";

type Options = { createHTML: (s: string) => string; createScript: (s: string) => string; createScriptURL: (s: string) => string };

describe("installTrustedTypes", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("creates a default policy that throws on every string", () => {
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
});
