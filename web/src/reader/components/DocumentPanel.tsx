import { Anchor, Badge, Button, Drawer, Group, Stack, Text } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import { Link } from "react-router";
import AuthorityBadge from "../../shared/components/AuthorityBadge";
import ExtractionBadge from "../../shared/components/ExtractionBadge";
import LifecycleBadge from "../../shared/components/LifecycleBadge";
import ConfidentialityBadge from "./ConfidentialityBadge";
import { type DocumentRow, originalPath } from "./DocumentTable";

interface Props {
  doc: DocumentRow | null;
  authorityRank?: number;
  onClose: () => void;
}

/** The right panel of the Library; a modal drawer below `md`. */
export function DocumentPanel({ doc, authorityRank, onClose }: Props) {
  const wide = useMediaQuery("(min-width: 62em)") ?? false;
  const supersededBy = doc?.superseded_by?.replace(/^doc:/, "") ?? null;
  return (
    <Drawer
      opened={doc !== null}
      onClose={onClose}
      closeButtonProps={{ "aria-label": "Close" }}
      position="right"
      title={doc?.title ?? ""}
      withOverlay={!wide}
      lockScroll={!wide}
      trapFocus={!wide}
      closeOnClickOutside={!wide}
    >
      {doc ? (
        <Stack gap="sm">
          <Group gap={6}>
            <AuthorityBadge name={doc.authority} rank={authorityRank} />
            <ConfidentialityBadge localOnly={doc.local_only} />
            <LifecycleBadge state={doc.state} />
            {doc.stale ? <LifecycleBadge state="stale" /> : null}
            <ExtractionBadge state={doc.extraction} />
          </Group>
          {doc.labels.length > 0 ? (
            <Group gap={4} aria-label="Labels">
              {doc.labels.map((l) => (
                <Badge key={l} variant="outline" tt="none" h="auto" styles={{ label: { whiteSpace: "normal", overflowWrap: "anywhere" } }}>
                  {l}
                </Badge>
              ))}
            </Group>
          ) : null}
          <Text size="sm">
            Source: {doc.source}
            {doc.source_ref ? ` (${doc.source_ref})` : ""}
          </Text>
          <Text size="sm">Group: {doc.group}</Text>
          {supersededBy ? (
            <Anchor component={Link} to={`/doc/${supersededBy}`}>
              Superseded by
            </Anchor>
          ) : null}
          <Group>
            <Button component={Link} to={`/doc/${doc.uuid}`}>
              Open
            </Button>
            <Button component="a" variant="default" href={originalPath(doc.uuid)} download>
              Download original
            </Button>
          </Group>
        </Stack>
      ) : null}
    </Drawer>
  );
}

export default DocumentPanel;
