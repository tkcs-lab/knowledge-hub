import { Alert, Anchor, Divider, Group, Stack, Switch, Table, Text, Title } from "@mantine/core";
import { Notifications } from "@mantine/notifications";
import "@mantine/notifications/styles.css";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import PdfPreview from "../components/PdfPreview";
import { useParams } from "react-router";
import { hubApi } from "../../shared/api/client";
import { ApiError, unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import { AiBadge } from "../../shared/components/AiBadge";
import { ExtractionBadge } from "../../shared/components/ExtractionBadge";
import StatusPage from "../../shared/components/StatusPage";
import { CANDIDATE_DECISIONS, CandidateCompare, HOLD_WORDS, INDEX_PREPARING } from "../components/CandidateCompare";
import { DecisionForm } from "../components/DecisionForm";
import { DiffView } from "../components/DiffView";
import { MarkdownView } from "../components/MarkdownView";
import { reasonText } from "../components/reasons";
import { TextFigures } from "../components/TextFigures";
import { ConfidentialityBadge } from "../components/ConfidentialityBadge";

/** The original beside the text: a PDF is shown, any other file is offered as a download. */
function OriginalBeside({ document, number, contentType }: { document: string; number: number; contentType: string }) {
  const pdf = contentType === "application/pdf";
  const original = useQuery({
    queryKey: ["review-original", document, number],
    enabled: pdf,
    queryFn: async () => {
      const r = await hubApi.GET("/api/v1/documents/{id}/original", {
        params: { path: { id: document }, query: { revision: number } },
        parseAs: "arrayBuffer",
      });
      if (r.data === undefined) throw new ApiError("internal", "The original could not be loaded.", r.response.status);
      return r.data as ArrayBuffer;
    },
  });
  return (
    <Stack gap="xs">
      <Text fw={600} size="sm">
        Original
      </Text>
      {pdf ? (
        original.data ? (
          <PdfPreview data={original.data} />
        ) : original.error ? (
          <Alert color="red">The original could not be loaded.</Alert>
        ) : (
          <Text c="dimmed">Loading…</Text>
        )
      ) : null}
      <Anchor href={`/api/v1/documents/${document}/original?revision=${number}`} download size="sm">
        Download the original
      </Anchor>
    </Stack>
  );
}

const CONVERTED_DECISIONS = new Set<string>(CANDIDATE_DECISIONS);

export default function Review() {
  const { rev = "" } = useParams();
  const [formatted, setFormatted] = useState(false);
  const review = useQuery({
    queryKey: queryKeys.review(rev),
    staleTime: 0,
    queryFn: async () =>
      unwrap(await hubApi.GET("/api/v1/reviews/{rev}", { params: { path: { rev } } })),
  });
  if (review.error instanceof ApiError) {
    if (review.error.status === 403) return <StatusPage kind={403} />;
    if (review.error.status === 404) return <StatusPage kind={404} />;
  }
  if (review.error) return <StatusPage kind={500} />;
  const r = review.data;
  if (!r) return <Text c="dimmed">Loading…</Text>;

  // The proposed text: the added and unchanged lines of the diff.
  const proposed = r.diff.lines
    .filter((l) => l.kind === "add" || l.kind === "context")
    .map((l) => l.text)
    .join("\n");

  // The decisions about a second text are made in CandidateCompare; an approval waits for the index.
  const formReview = {
    ...r,
    decisions: r.decisions.filter(
      (d) => !CONVERTED_DECISIONS.has(d) && !(r.index_ready === false && (d === "approve" || d === "accept_degraded")),
    ),
  };
  const showCompare =
    r.candidate !== null || (r.rollback_targets ?? []).length > 0 || r.decisions.some((d) => CONVERTED_DECISIONS.has(d));

  const facts: [string, string][] = [
    ["Document", r.document],
    ["Group", r.group],
    ["Revision", String(r.number)],
    ["Authority", r.authority],
    ["Policy", r.policy],
    ["Approver group", r.approver_group],
    ["Submitted by", `${r.submitter} (${r.submitter_type})`],
    ["Submitted", r.submitted_at],
    ["Source", `${r.source} ${r.source_ref}`],
    ["Content type", r.content_type],
    ["State", r.state],
    ["Summary", r.summary],
  ];

  return (
    <Stack>
      <Notifications />
      <Group gap="xs">
        <Title order={1} size="h2">
          {r.title}
        </Title>
        <ConfidentialityBadge localOnly={r.local_only} />
      </Group>
      <Table aria-label="Facts" withRowBorders={false}>
        <Table.Tbody>
          {facts.map(([k, v]) => (
            <Table.Tr key={k}>
              <Table.Th w={160}>{k}</Table.Th>
              <Table.Td>{v}</Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>

      <Title order={2} size="h3">
        Source changes
      </Title>
      <DiffView lines={r.diff.lines} truncated={r.diff.truncated} />

      <Title order={2} size="h3">
        Metadata changes
      </Title>
      <Table aria-label="Metadata changes">
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Field</Table.Th>
            <Table.Th>Published</Table.Th>
            <Table.Th>Proposed</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {r.meta.map((m) => (
            <Table.Tr key={m.field} data-changed={m.changed}>
              <Table.Td>{m.field}</Table.Td>
              <Table.Td>{m.published}</Table.Td>
              <Table.Td>{m.proposed}</Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>

      <Switch label="Show formatted" checked={formatted} onChange={(e) => setFormatted(e.currentTarget.checked)} />
      {formatted ? <MarkdownView source={proposed} /> : null}

      {r.extraction ? (
        <Stack gap="xs">
          <Title order={2} size="h3">
            Extraction
          </Title>
          <Group>
            <ExtractionBadge state={r.extraction.state} />
            {r.extraction.reasons.includes("ai_descriptions") ? <AiBadge /> : null}
          </Group>
          {r.extraction.reasons.map((reason) => (
            <Text key={reason} size="sm">
              {reasonText(reason)}
            </Text>
          ))}
          <TextFigures metrics={r.extraction.figures} />
        </Stack>
      ) : null}

      {r.hold_reason ? (
        <Alert color="yellow" title="Held by the policy" role="status">
          {HOLD_WORDS[r.hold_reason]}
        </Alert>
      ) : null}
      {r.index_ready === false ? (
        <Alert color="blue" role="status">
          {INDEX_PREPARING}
        </Alert>
      ) : null}

      {showCompare ? (
        <>
          <Divider />
          <CandidateCompare
            review={r}
            onReload={() => void review.refetch()}
            originalView={
              r.candidate ? <OriginalBeside document={r.document} number={r.number} contentType={r.content_type} /> : undefined
            }
          />
        </>
      ) : null}

      <Divider />
      <DecisionForm review={formReview} onReload={() => void review.refetch()} />
    </Stack>
  );
}
