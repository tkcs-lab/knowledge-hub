import { Badge } from "@mantine/core";

const STATES: Record<string, { label: string; color: string }> = {
  passed: { label: "Extraction passed", color: "green" },
  degraded: { label: "Extraction degraded", color: "yellow" },
  failed: { label: "Extraction failed", color: "red" },
};

/** The quality of the extracted text; shows nothing without one. Not an authority. */
export function ExtractionBadge({ state }: { state: string | null | undefined }) {
  const known = state ? STATES[state] : undefined;
  if (!known) return null;
  return (
    <Badge color={known.color} variant="light" tt="none">
      {known.label}
    </Badge>
  );
}

export default ExtractionBadge;
