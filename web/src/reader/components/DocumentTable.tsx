import { ActionIcon, Anchor, Group, Menu, Text } from "@mantine/core";
import { useMemo } from "react";
import { useNavigate } from "react-router";
import type { components } from "../../shared/api/schema";
import AuthorityBadge from "../../shared/components/AuthorityBadge";
import DataTable, { type DataColumn } from "../../shared/components/DataTable";
import ExtractionBadge from "../../shared/components/ExtractionBadge";
import LifecycleBadge from "../../shared/components/LifecycleBadge";
import { useIsLocalZone, ConfidentialityBadge } from "./ConfidentialityBadge";
import { isHttpUrl } from "../../shared/security/safeUrl";

export type DocumentRow = components["schemas"]["DocumentRow"];

export const originalPath = (uuid: string) => `/api/v1/documents/${uuid}/original`;

function RowMenu({ doc }: { doc: DocumentRow }) {
  const navigate = useNavigate();
  const copy = () => {
    try {
      void navigator.clipboard?.writeText(`${location.origin}${doc.url ?? `/doc/${doc.uuid}`}`);
    } catch {
      // no clipboard: nothing to do
    }
  };
  return (
    <Menu position="bottom-end">
      <Menu.Target>
        <ActionIcon variant="subtle" color="gray" aria-label={`Actions for ${doc.title}`}>
          ⋯
        </ActionIcon>
      </Menu.Target>
      <Menu.Dropdown>
        <Menu.Item onClick={() => navigate(`/doc/${doc.uuid}`)}>Open</Menu.Item>
        {isHttpUrl(doc.source_url) ? (
          <Menu.Item component="a" href={doc.source_url} target="_blank" rel="noopener noreferrer">
            Open original source
          </Menu.Item>
        ) : null}
        <Menu.Item component="a" href={originalPath(doc.uuid)} download>
          Download original
        </Menu.Item>
        <Menu.Item onClick={copy}>Copy link</Menu.Item>
      </Menu.Dropdown>
    </Menu>
  );
}

interface Props {
  rows: DocumentRow[];
  authorityRanks?: Record<string, number>;
  nextCursor: string | null;
  onCursor: (cursor: string | null) => void;
  /** A title was chosen: the document panel opens. */
  onSelect: (doc: DocumentRow) => void;
  loading?: boolean;
}

export function DocumentTable({ rows, authorityRanks = {}, nextCursor, onCursor, onSelect, loading }: Props) {
  const local = useIsLocalZone();
  const columns = useMemo<DataColumn<DocumentRow>[]>(
    () => [
      {
        id: "title",
        header: "Title",
        minWidth: 220,
        cell: (d) => (
          <Anchor component="button" type="button" onClick={() => onSelect(d)} ta="left">
            {d.title}
          </Anchor>
        ),
      },
      { id: "authority", header: "Authority", cell: (d) => <AuthorityBadge name={d.authority} rank={authorityRanks[d.authority]} /> },
      {
        id: "lifecycle",
        header: "Lifecycle",
        cell: (d) => (
          <Group gap={4}>
            <LifecycleBadge state={d.state} />
            {d.stale ? <LifecycleBadge state="stale" /> : null}
            {d.superseded_by ? <LifecycleBadge state="retired" /> : null}
          </Group>
        ),
      },
      { id: "labels", header: "Labels", cell: (d) => <Text size="sm">{d.labels.join(", ")}</Text> },
      ...(local
        ? [{ id: "confidentiality", header: "Confidentiality", cell: (d: DocumentRow) => <ConfidentialityBadge localOnly={d.local_only} /> }]
        : []),
      { id: "group", header: "Group", cell: (d) => d.group },
      { id: "updated", header: "Updated", nowrap: true, cell: (d) => d.updated_at.slice(0, 10) },
      { id: "review_by", header: "Review by", nowrap: true, cell: (d) => d.review_by ?? "" },
      { id: "extraction", header: "Extraction", cell: (d) => <ExtractionBadge state={d.extraction} /> },
      { id: "actions", header: "Actions", cell: (d) => <RowMenu doc={d} /> },
    ],
    [onSelect, authorityRanks, local],
  );
  return (
    <DataTable
      columns={columns}
      data={rows}
      nextCursor={nextCursor}
      onCursor={onCursor}
      loading={loading}
      emptyTitle="No documents match."
      caption="Documents"
      getRowId={(d) => d.uuid}
    />
  );
}

export default DocumentTable;
