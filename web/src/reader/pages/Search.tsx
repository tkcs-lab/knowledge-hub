import {
  Alert,
  Anchor,
  Badge,
  Button,
  Group,
  Highlight,
  MultiSelect,
  SegmentedControl,
  Stack,
  Switch,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { hubApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys, staleTime } from "../../shared/api/queries";
import type { components } from "../../shared/api/schema";
import { AiBadge } from "../../shared/components/AiBadge";
import { AuthorityBadge } from "../../shared/components/AuthorityBadge";
import { Assessment } from "../components/Assessment";
import { slug } from "../components/MarkdownView";
import { ConfidentialityBadge } from "../components/ConfidentialityBadge";

type Hit = components["schemas"]["SearchHit"];

export const PRESETS = ["Discover", "Find a document", "Authoritative only", "Include history"] as const;
type Preset = (typeof PRESETS)[number];

export const KEYWORD_NOTICE = "Keyword search only: meaning search is unavailable right now.";

/** `/doc/<uuid>#page=<n>` for a page, `#h-<slug>` for a heading, else the bare url. */
export function hitLink(hit: Hit): string | null {
  if (!hit.url) return null;
  if (hit.page_from != null) return `${hit.url}#page=${hit.page_from}`;
  const path = Array.isArray(hit.heading_path) ? (hit.heading_path as unknown[]).map(String) : [];
  const heading = path.at(-1);
  return heading ? `${hit.url}#h-${slug(heading)}` : hit.url;
}

function terms(q: string): string[] {
  return q.split(/\s+/).filter((t) => t.length > 0);
}

export default function Search() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const preset = (PRESETS.find((p) => p === params.get("preset")) ?? "Discover") as Preset;
  const authority = params.getAll("authority");
  const labels = params.getAll("label");
  const history = params.get("history") === "1" || preset === "Include history";
  const [text, setText] = useState(q);

  const update = (change: (p: URLSearchParams) => void) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        change(next);
        return next;
      },
      { replace: true },
    );
  const setMany = (key: string, values: string[]) =>
    update((p) => {
      p.delete(key);
      for (const v of values) p.append(key, v);
    });

  const facets = useQuery({
    queryKey: queryKeys.facets,
    staleTime: staleTime.facets,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/facets")),
  });
  const top = [...(facets.data?.authority ?? [])].sort((a, b) => b.rank - a.rank)[0]?.name;
  const labelOptions = (facets.data?.facets ?? []).flatMap((f) => f.values.map((v) => `${f.prefix}${v.label}`));

  const trimmed = q.trim();
  const findDocument = preset === "Find a document";
  const searchParams = {
    q: trimmed,
    limit: 20,
    ...(authority.length ? { authority } : {}),
    ...(labels.length ? { labels } : {}),
    ...(history ? { include_outdated: true } : {}),
    ...(preset === "Authoritative only" && top ? { min_authority: top } : {}),
  };

  const hits = useQuery({
    queryKey: queryKeys.search(searchParams),
    staleTime: staleTime.list,
    enabled: trimmed !== "" && !findDocument && (preset !== "Authoritative only" || top !== undefined),
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/search", { params: { query: searchParams as never } })),
  });
  const documents = useQuery({
    queryKey: queryKeys.documents({ q_title: trimmed.slice(0, 100), ...(history ? { include_superseded: true } : {}) }),
    staleTime: staleTime.list,
    enabled: trimmed !== "" && findDocument,
    queryFn: async () =>
      unwrap(
        await hubApi.GET("/api/v1/documents", {
          params: {
            query: { q_title: trimmed.slice(0, 100), limit: 20, ...(history ? { include_superseded: true } : {}) } as never,
          },
        }),
      ),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    update((p) => (text.trim() ? p.set("q", text.trim()) : p.delete("q")));
  };

  const highlight = terms(trimmed);
  const loading = findDocument ? documents.isLoading : hits.isLoading;
  const error = findDocument ? documents.error : hits.error;

  return (
    <Stack>
      <Title order={1} size="h2">
        Search
      </Title>
      <form onSubmit={submit} role="search">
        <Group align="flex-end">
          <TextInput
            aria-label="Search the knowledge"
            placeholder="What are you looking for?"
            value={text}
            onChange={(e) => setText(e.currentTarget.value)}
            maxLength={findDocument ? 100 : 1000}
            style={{ flex: 1 }}
          />
          <Button type="submit">Search</Button>
        </Group>
      </form>
      <SegmentedControl
        aria-label="Search preset"
        data={[...PRESETS]}
        value={preset}
        onChange={(v) => update((p) => (v === "Discover" ? p.delete("preset") : p.set("preset", v)))}
      />
      <Group align="flex-end">
        {!findDocument ? (
          <>
            <MultiSelect
              label="Authority"
              data={(facets.data?.authority ?? []).map((a) => a.name)}
              value={authority}
              onChange={(v) => setMany("authority", v)}
              clearable
            />
            <MultiSelect
              label="Labels"
              data={labelOptions}
              value={labels}
              onChange={(v) => setMany("label", v)}
              searchable
              clearable
            />
          </>
        ) : null}
        <Switch
          label="Include history"
          checked={history}
          disabled={preset === "Include history"}
          onChange={(e) => update((p) => (e.currentTarget.checked ? p.set("history", "1") : p.delete("history")))}
        />
      </Group>

      {!findDocument && hits.data?.mode === "keyword" ? (
        <Alert color="yellow" role="status">
          {KEYWORD_NOTICE}
        </Alert>
      ) : null}
      {error ? (
        <Alert color="red" role="alert">
          {error.message}
        </Alert>
      ) : null}
      {trimmed === "" ? <Text c="dimmed">Type a question or a title to search.</Text> : null}
      {loading ? <Text c="dimmed">Searching…</Text> : null}

      {findDocument
        ? (documents.data?.items ?? []).map((d) => (
            <Stack key={d.uuid} gap={2} component="article">
              <Group gap="xs">
                <Anchor component={Link} to={d.url ?? `/doc/${d.uuid}`} fw={600}>
                  {d.title}
                </Anchor>
                <AuthorityBadge name={d.authority} />
                <ConfidentialityBadge localOnly={d.local_only} />
              </Group>
              <Text size="sm" c="dimmed">
                {d.source_ref} · {d.group}
              </Text>
            </Stack>
          ))
        : (hits.data?.hits ?? []).map((h) => <HitView key={`${h.id}-${h.page_from}-${h.snippet}`} hit={h} highlight={highlight} />)}

      {trimmed !== "" && !loading && !error && (findDocument ? documents.data?.items.length === 0 : hits.data?.hits.length === 0) ? (
        <Text>No results.</Text>
      ) : null}
    </Stack>
  );
}

const TABLE_UNCERTAIN_LINE = "Table headings or checkboxes not confirmed: check the original";

/** The converter writes "<" and "|" inside table cells as entities; show them as the characters. */
function decodeSnippet(s: string): string {
  return s.replaceAll("&lt;", "<").replaceAll("&#124;", "|");
}

function HitView({ hit, highlight }: { hit: Hit; highlight: string[] }) {
  const link = hitLink(hit);
  const where = [
    hit.page_from != null ? `page ${hit.page_from}${hit.page_to != null && hit.page_to !== hit.page_from ? `–${hit.page_to}` : ""}` : null,
    Array.isArray(hit.heading_path) && hit.heading_path.length ? (hit.heading_path as unknown[]).join(" › ") : null,
  ].filter(Boolean);
  return (
    <Stack gap={2} component="article">
      <Group gap="xs">
        {link ? (
          <Anchor component={Link} to={link} fw={600}>
            {hit.title}
          </Anchor>
        ) : (
          <Text fw={600}>{hit.title}</Text>
        )}
        <AuthorityBadge name={hit.authority} />
        <ConfidentialityBadge localOnly={hit.local_only} />
        {hit.outdated ? <Badge color="gray">history</Badge> : null}
        {hit.stale ? <Badge color="yellow">stale</Badge> : null}
        {hit.ai_generated ? <AiBadge /> : null}
      </Group>
      {where.length ? (
        <Text size="xs" c="dimmed">
          {where.join(" · ")}
        </Text>
      ) : null}
      <Highlight highlight={highlight} size="sm" style={{ whiteSpace: "pre-wrap" }}>
        {decodeSnippet(hit.snippet)}
      </Highlight>
      {hit.assessment === "uncertain" || hit.assessment === "failed" ? (
        <Assessment assessment={hit.assessment} reasons={hit.assessment_reasons} provisional={hit.provisional} compact />
      ) : null}
      {hit.table_uncertain === true ? <Text size="xs">{TABLE_UNCERTAIN_LINE}</Text> : null}
    </Stack>
  );
}
