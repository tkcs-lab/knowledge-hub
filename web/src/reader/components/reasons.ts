/** The reason codes `processing/quality.py` emits, in words (plan 3.11). */
const REASONS: Record<string, string> = {
  partial: "some pages could not be converted",
  pages_without_text: "some pages have no text (scanned without OCR)",
  little_text: "very little text was extracted",
  table_errors: "some tables could not be read",
  password_protected: "the file is password protected",
  corrupt: "the file is damaged",
  unsupported: "the format is not supported",
  too_many_pages: "the file has too many pages",
  timeout_total: "processing took too long",
  converter_error: "the converter failed",
};

/** A reason code in words; an unknown code is shown as itself. */
export function reasonText(code: string): string {
  return REASONS[code] ?? code;
}

/** The reason codes of a rendition's `quality` object (any shape), as a list. */
export function qualityReasons(quality: unknown): string[] {
  if (typeof quality !== "object" || quality === null) return [];
  const r = (quality as { reasons?: unknown }).reasons;
  return Array.isArray(r) ? r.filter((x): x is string => typeof x === "string") : [];
}
