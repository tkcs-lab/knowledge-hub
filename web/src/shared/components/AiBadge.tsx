import { Badge } from "@mantine/core";

/** Marks text a model generated from pictures; not a statement of the document. */
export function AiBadge() {
  return (
    <Badge color="violet" variant="light" tt="none">
      AI-generated, unverified
    </Badge>
  );
}

export default AiBadge;
