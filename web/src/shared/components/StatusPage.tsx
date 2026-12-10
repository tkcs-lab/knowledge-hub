import { Stack, Text, Title } from "@mantine/core";

export type StatusKind = 403 | 404 | 500 | "403" | "404" | "500" | "empty";

interface Props {
  kind: StatusKind;
  /** The heading of an `empty` page. */
  title?: string;
  /** The error reference of a 500 page. */
  reference?: string;
}

export function statusText(kind: StatusKind, title = "", reference = ""): string {
  switch (String(kind)) {
    case "403":
      return "You cannot open this page.";
    case "404":
      return "This document does not exist or you cannot open it.";
    case "500":
      return `Something went wrong. Reference: ${reference}`;
    default:
      return title;
  }
}

export function StatusPage({ kind, title, reference }: Props) {
  const text = statusText(kind, title, reference);
  return (
    <Stack gap="xs" role={String(kind) === "500" ? "alert" : undefined}>
      <Title order={1} size="h2">
        {text}
      </Title>
      {String(kind) === "empty" ? null : <Text c="dimmed">{String(kind)}</Text>}
    </Stack>
  );
}

export default StatusPage;
