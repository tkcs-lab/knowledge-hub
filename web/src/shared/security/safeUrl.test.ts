import { describe, expect, it } from "vitest";
import { isHttpUrl } from "./safeUrl";

describe("isHttpUrl", () => {
  it("accepts http and https", () => {
    expect(isHttpUrl("https://example.test/a?b=1")).toBe(true);
    expect(isHttpUrl("http://example.test")).toBe(true);
  });
  it("refuses other schemes, relative and empty values", () => {
    for (const v of ["javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,x", "file:///etc/passwd", "/doc/1", "not a url", "", null, undefined]) {
      expect(isHttpUrl(v)).toBe(false);
    }
  });
});
