import { Alert, Anchor, Button, Group, Stack, Tabs, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useLocation, useParams, Link } from "react-router";
import { hubApi } from "../../shared/api/client";
import { ApiError, unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import type { components } from "../../shared/api/schema";
import AiBadge from "../../shared/components/AiBadge";
import AuthorityBadge from "../../shared/components/AuthorityBadge";
import ExtractionBadge from "../../shared/components/ExtractionBadge";
import LifecycleBadge from "../../shared/components/LifecycleBadge";
import StatusPage from "../../shared/components/StatusPage";
import { useDocumentContent } from "../components/documentContent";
import { Assessment } from "../components/Assessment";
import HistoryTab from "../components/HistoryTab";
import MarkdownView from "../components/MarkdownView";
import PdfPreview from "../components/PdfPreview";
import ProcessingTab from "../components/ProcessingTab";
import { qualityReasons, reasonText } from "../components/reasons";
import StoredTextTab from "../components/StoredTextTab";
import { ConfidentialityBadge } from "../components/ConfidentialityBadge";

type Detail = components["schemas"]["DocumentDetail"];

const TEXT_TYPES = ["text/markdown", "text/plain"];

function isAiGenerated(doc: Detail): boolean {
  return doc.ai_generated_content === true || qualityReasons(doc.rendition?.quality).includes("ai_descriptions");
}

function Preview({ doc, id, revision, hash }: { doc: Detail; id: string; revision?: number; hash: string }) {
  const pdf = doc.content_type === "application/pdf";
  const content = useDocumentContent(id, revision, !pdf);
  const original = useQuery({
    queryKey: ["document", id, "original", revision ?? null],
    enabled: pdf,
    queryFn: async () => {
      const r = await hubApi.GET("/api/v1/documents/{id}/original", {
        params: { path: { id }, query: revision === undefined ? {} : { revision } },
        parseAs: "arrayBuffer",
      });
      if (r.data === undefined) throw new ApiError("internal", "The original could not be loaded.", r.response.status);
      return r.data as ArrayBuffer;
    },
  });

  // `#h-<slug>` opens the heading of the text.
  useEffect(() => {
    if (!content.data || !hash.startsWith("#h-")) return;
    document.getElementById(decodeURIComponent(hash.slice(1)))?.scrollIntoView?.();
  }, [content.data, hash]);

  const degraded = pdf ? doc.rendition?.state === "degraded" : content.data?.extraction === "degraded";
  const reasons = qualityReasons(doc.rendition?.quality);
  const page = /^#page=(\d+)$/.exec(hash);
  const authored = TEXT_TYPES.includes(doc.content_type);

  return (
    <Stack>
      {isAiGenerated(doc) ? (
        <Group>
          <AiBadge />
        </Group>
      ) : null}
      {doc.table_uncertain === true ? <Text size="sm">Table headings or checkboxes not confirmed: check the original</Text> : null}
      {degraded ? (
        <Alert color="yellow" title={`Extraction is incomplete: ${reasons.map(reasonText).join(", ") || "reason unknown"}`}>
          {reasons.map((c) => (
            <Text key={c} size="sm">
              {reasonText(c)}
            </Text>
          ))}
        </Alert>
      ) : null}
      {pdf ? (
        original.data ? (
          <PdfPreview data={original.data} page={page ? Number(page[1]) : 1} />
        ) : original.error ? (
          <Alert color="red">The original could not be loaded.</Alert>
        ) : (
          <Text c="dimmed">Loading…</Text>
        )
      ) : content.data ? (
        <Stack gap="xs">
          <Group>
            <Text fw={600} size="sm">
              {authored ? "Document text" : "Extracted text"}
            </Text>
            {authored ? null : <ExtractionBadge state={content.data.extraction} />}
          </Group>
          <MarkdownView source={content.data.body} />
          {content.data.truncated ? <Text size="sm">The text is cut here.</Text> : null}
        </Stack>
      ) : content.error ? (
        <Alert color="red">The text could not be loaded.</Alert>
      ) : (
        <Text c="dimmed">Loading…</Text>
      )}
    </Stack>
  );
}

function Details({ doc }: { doc: Detail }) {
  const rows = Object.entries(doc)
    .filter(([k]) => k !== "local_only")
    .map(([k, v]): [string, string] => [
    k,
    v === null || v === undefined ? "" : typeof v === "object" ? JSON.stringify(v) : String(v),
  ]);
  return (
    <dl aria-label="Details" style={{ display: "grid", gridTemplateColumns: "max-content 1fr", gap: "4px 16px" }}>
      {rows.map(([k, v]) => (
        <div key={k} style={{ display: "contents" }}>
          <dt style={{ fontWeight: 600 }}>{k}</dt>
          <dd style={{ margin: 0, overflowWrap: "anywhere" }}>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export default function Document() {
  const { uuid = "", number } = useParams();
  const { hash } = useLocation();
  const [copied, setCopied] = useState(false);
  const revision = number === undefined ? undefined : Number(number);
  const doc = useQuery({
    queryKey: queryKeys.document(uuid),
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/documents/{id}", { params: { path: { id: uuid } } })),
  });

  if (doc.error instanceof ApiError && doc.error.status === 404) return <StatusPage kind={404} />;
  if (doc.error instanceof ApiError && doc.error.status === 403) return <StatusPage kind={403} />;
  if (doc.error) return <StatusPage kind={500} reference={doc.error instanceof ApiError ? (doc.error.ref ?? "") : ""} />;
  const d = doc.data;
  if (!d) return <Text c="dimmed">Loading…</Text>;

  const supersededBy = d.superseded_by.replace(/^doc:/, "");
  const suffix = revision === undefined ? "" : `?revision=${revision}`;
  const link = d.url ?? `/doc/${uuid}`;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(new URL(link, location.origin).toString());
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <Stack>
      <Title order={1} size="h2">
        {d.title}
      </Title>
      <Group>
        <AuthorityBadge name={d.authority} />
        <ConfidentialityBadge localOnly={d.local_only} />
        <LifecycleBadge state={d.state} />
        {d.stale ? <LifecycleBadge state="stale" /> : null}
        {revision !== undefined ? <Text size="sm">Revision {revision}</Text> : null}
      </Group>
      {supersededBy ? (
        <Text>
          Superseded by{" "}
          <Anchor component={Link} to={`/doc/${supersededBy}`}>
            {d.superseded_by_title ?? supersededBy}
          </Anchor>
        </Text>
      ) : null}
      <Assessment
        assessment={d.assessment}
        reasons={d.assessment_reasons}
        provisional={d.provisional}
        findings={d.findings}
        documentId={uuid}
      />
      <Group>
        <Button component="a" href={`/api/v1/documents/${uuid}/original${suffix}`} download variant="default">
          Download original
        </Button>
        <Button variant="default" onClick={() => void copy()}>
          {copied ? "Link copied" : "Copy link"}
        </Button>
      </Group>
      <Tabs defaultValue="preview" keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="preview">Preview</Tabs.Tab>
          <Tabs.Tab value="text">Stored text</Tabs.Tab>
          <Tabs.Tab value="details">Details</Tabs.Tab>
          <Tabs.Tab value="history">History</Tabs.Tab>
          <Tabs.Tab value="processing">Processing</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="preview" pt="md">
          <Preview doc={d} id={uuid} revision={revision} hash={hash} />
        </Tabs.Panel>
        <Tabs.Panel value="text" pt="md">
          <StoredTextTab id={uuid} revision={revision} aiGenerated={isAiGenerated(d)} />
        </Tabs.Panel>
        <Tabs.Panel value="details" pt="md">
          <Details doc={d} />
        </Tabs.Panel>
        <Tabs.Panel value="history" pt="md">
          <HistoryTab id={uuid} />
        </Tabs.Panel>
        <Tabs.Panel value="processing" pt="md">
          <ProcessingTab rendition={d.rendition ?? null} />
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}
