import { Alert, Code, Group, Stack, Switch, Text } from "@mantine/core";
import { useState } from "react";
import { ApiError } from "../../shared/api/errors";
import AiBadge from "../../shared/components/AiBadge";
import ExtractionBadge from "../../shared/components/ExtractionBadge";
import { useDocumentContent } from "./documentContent";
import MarkdownView from "./MarkdownView";

interface Props {
  /** The bare UUID of the document. */
  id: string;
  revision?: number;
  /** The document holds text a model wrote. */
  aiGenerated: boolean;
}

/** The text the hub stores for the document, as its source or formatted. */
export function StoredTextTab({ id, revision, aiGenerated }: Props) {
  const [formatted, setFormatted] = useState(false);
  const content = useDocumentContent(id, revision);

  if (content.error instanceof ApiError && content.error.status === 404) {
    return <Text>No stored text is available for this revision.</Text>;
  }
  if (!content.data) {
    return content.error ? <Alert color="red">The text could not be loaded.</Alert> : <Text c="dimmed">Loading…</Text>;
  }

  const { body, extraction, format, truncated } = content.data;
  const markdown = format === "markdown";
  return (
    <Stack>
      <Group>
        <Text fw={600} size="sm">
          {markdown ? "Stored Markdown" : "Stored plain text"}
        </Text>
        <ExtractionBadge state={extraction} />
        {aiGenerated ? <AiBadge /> : null}
      </Group>
      {markdown ? (
        <Switch label="Show formatted" checked={formatted} onChange={(e) => setFormatted(e.currentTarget.checked)} />
      ) : null}
      {markdown && formatted ? (
        <MarkdownView source={body} />
      ) : (
        <Code block aria-label="Stored text" role="region" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
          {body}
        </Code>
      )}
      {truncated ? <Text size="sm">The text is cut here.</Text> : null}
    </Stack>
  );
}

export default StoredTextTab;
