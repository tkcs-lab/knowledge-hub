import { describe, expect, it } from "vitest";
import { qualityReasons, reasonText } from "./reasons";

describe("reasonText", () => {
  it.each([
    ["unreadable_text", "most of the text, or of one part of it, is unreadable"],
    ["some_unreadable_text", "some characters are unreadable; compare the text with the original"],
    ["invalid_encoding", "the converter returned text that is not valid"],
    ["text_recovered", "some pages were read by OCR because their text could not be read"],
    ["text_repaired", "some symbols or hyphens were restored from the font or the drawn page"],
    ["recovery_incomplete", "some pages read by OCR are missing text; compare them with the original"],
    ["table_unclear", "some tables have column headings or checkboxes that are not confirmed; compare them with the original"],
    ["not_checked", "this text is older than the check for unreadable text"],
  ])("%s has its text", (code, start) => {
    expect(reasonText(code)).toContain(start);
    expect(reasonText(code)).not.toBe(code);
  });

  it("shows an unknown code as itself", () => {
    expect(reasonText("something_else")).toBe("something_else");
  });
});

describe("qualityReasons", () => {
  it("lists the string reasons of any shape", () => {
    expect(qualityReasons({ reasons: ["a", 1, "b"] })).toEqual(["a", "b"]);
    expect(qualityReasons(null)).toEqual([]);
  });
});
