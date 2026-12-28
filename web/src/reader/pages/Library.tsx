import { Anchor, Breadcrumbs, Button, Grid, Group, Menu, MultiSelect, Select, Stack, Switch, TextInput, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { hubApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys, staleTime } from "../../shared/api/queries";
import StatusPage from "../../shared/components/StatusPage";
import { useBranding } from "../../shared/theme/BrandingProvider";
import { useIsLocalZone } from "../components/ConfidentialityBadge";
import DocumentPanel from "../components/DocumentPanel";
import DocumentTable, { type DocumentRow } from "../components/DocumentTable";
import FacetTree from "../components/FacetTree";

export type LibraryScope =
  | { kind: "all" }
  | { kind: "facet"; prefix: string; label: string | null }
  | { kind: "source"; value: string }
  | { kind: "group"; value: string };

/** The route of 3.3: `/library`, `/library/<prefix>/<label>`, `/library/source/<source>`, `/library/group/<group>`. */
export function parseLibraryPath(splat: string | undefined): LibraryScope | null {
  const parts = (splat ?? "")
    .split("/")
    .filter((p) => p !== "")
    .map((p) => {
      try {
        return decodeURIComponent(p);
      } catch {
        return p;
      }
    });
  if (parts.length === 0) return { kind: "all" };
  if (parts.length > 2) return null;
  const [first, second] = parts;
  if (first === "source" || first === "group") {
    return second === undefined ? { kind: "all" } : { kind: first, value: second };
  }
  if (first.endsWith(":")) return { kind: "facet", prefix: first, label: second ?? null };
  return null;
}

export const SORTS = [
  { value: "updated_desc", label: "Updated, newest first" },
  { value: "updated_asc", label: "Updated, oldest first" },
  { value: "title_asc", label: "Title, A to Z" },
  { value: "title_desc", label: "Title, Z to A" },
  { value: "review_by_asc", label: "Review by, soonest first" },
] as const;
const CONFIDENTIALITY_OPTIONS = [
  { value: "all", label: "All" },
  { value: "shared", label: "Shared" },
  { value: "local_only", label: "Confidential – local only" },
];
type SortValue = (typeof SORTS)[number]["value"];

export default function Library() {
  const splat = useParams()["*"];
  const scope = parseLibraryPath(splat);
  const config = useBranding();
  const local = useIsLocalZone();
  const [search, setSearch] = useSearchParams();

  const authority = search.getAll("authority");
  const stale = search.get("stale") === "1";
  const superseded = search.get("superseded") === "1";
  const after = search.get("after") ?? "";
  const before = search.get("before") ?? "";
  const confidentiality = ["shared", "local_only"].includes(search.get("confidentiality") ?? "") ? search.get("confidentiality") : null;
  const qParam = search.get("q") ?? "";
  const sort = (SORTS.find((s) => s.value === search.get("sort"))?.value ?? "updated_desc") as SortValue;
  const selected = search.get("doc");

  const update = (change: (p: URLSearchParams) => void) =>
    setSearch(
      (prev) => {
        const next = new URLSearchParams(prev);
        change(next);
        return next;
      },
      { replace: true },
    );
  const setOrDelete = (p: URLSearchParams, key: string, value: string) => (value ? p.set(key, value) : p.delete(key));

  const [q, setQ] = useState(qParam);
  useEffect(() => {
    if (q === qParam) return;
    const t = setTimeout(() => update((p) => setOrDelete(p, "q", q.trim().slice(0, 100))), 300);
    return () => clearTimeout(t);
  }, [q]);

  const [paging, setPaging] = useState<{ key: string; cursor: string | null }>({ key: "", cursor: null });

  const params = useMemo(() => {
    const p: Record<string, unknown> = { sort, limit: 50 };
    if (scope?.kind === "facet") {
      p.prefix = scope.prefix;
      if (scope.label) p.label = scope.label;
    }
    if (scope?.kind === "source") p.source = scope.value;
    if (scope?.kind === "group") p.group = scope.value;
    if (authority.length) p.authority = authority;
    if (stale) p.stale = true;
    if (superseded) p.include_superseded = true;
    if (after) p.updated_after = after;
    if (before) p.updated_before = before;
    if (qParam) p.q_title = qParam;
    if (local && confidentiality) p.confidentiality = confidentiality;
    return p;
  }, [splat, sort, authority.join("|"), stale, superseded, after, before, qParam, local, confidentiality]);
  const filterKey = JSON.stringify(params);
  const cursor = paging.key === filterKey ? paging.cursor : null;

  const facets = useQuery({
    queryKey: queryKeys.facets,
    staleTime: staleTime.facets,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/facets")),
  });
  const documents = useQuery({
    queryKey: queryKeys.documents({ ...params, cursor }),
    staleTime: staleTime.list,
    enabled: scope !== null,
    queryFn: async () =>
      unwrap(
        await hubApi.GET("/api/v1/documents", {
          params: { query: { ...params, ...(cursor ? { cursor } : {}) } as never },
        }),
      ),
  });

  if (scope === null) return <StatusPage kind="404" />;

  const ranks = Object.fromEntries((facets.data?.authority ?? []).map((a) => [a.name, a.rank]));
  const rows = documents.data?.items ?? [];
  const chosen: DocumentRow | null = rows.find((d) => d.uuid === selected) ?? null;

  const crumbs: { label: string; to?: string }[] = [{ label: "Library", to: "/library" }];
  if (scope.kind === "facet") {
    const title = config.facets.find((f) => f.prefix === scope.prefix)?.title ?? scope.prefix;
    crumbs.push({ label: title, to: scope.label ? `/library/${scope.prefix}` : undefined });
    if (scope.label) crumbs.push({ label: `${scope.prefix}${scope.label}` });
  } else if (scope.kind === "source" || scope.kind === "group") {
    crumbs.push({ label: scope.kind === "source" ? "Sources" : "Groups", to: `/library/${scope.kind}` });
    crumbs.push({ label: scope.value });
  }
  const sortLabel = SORTS.find((s) => s.value === sort)?.label;

  return (
    <Grid>
      <Grid.Col span={{ base: 12, md: 3 }}>{facets.data ? <FacetTree facets={facets.data} /> : null}</Grid.Col>
      <Grid.Col span={{ base: 12, md: 9 }}>
        <Stack>
          <Breadcrumbs aria-label="Breadcrumb">
            {crumbs.map((c) =>
              c.to ? (
                <Anchor key={c.label} component={Link} to={c.to}>
                  {c.label}
                </Anchor>
              ) : (
                <span key={c.label}>{c.label}</span>
              ),
            )}
          </Breadcrumbs>
          <Title order={1} size="h2">
            {crumbs[crumbs.length - 1].label}
          </Title>
          <Group align="flex-end">
            <MultiSelect
              label="Authority"
              data={(facets.data?.authority ?? []).map((a) => a.name)}
              value={authority}
              onChange={(v) =>
                update((p) => {
                  p.delete("authority");
                  v.forEach((a) => p.append("authority", a));
                })
              }
              clearable
            />
            {local ? (
              <Select
                label="Confidentiality"
                data={CONFIDENTIALITY_OPTIONS}
                value={confidentiality ?? "all"}
                allowDeselect={false}
                onChange={(v) => update((p) => setOrDelete(p, "confidentiality", v && v !== "all" ? v : ""))}
              />
            ) : null}
            <TextInput label="Title" value={q} onChange={(e) => setQ(e.currentTarget.value)} maxLength={100} />
            <TextInput
              label="Updated after"
              type="date"
              value={after}
              onChange={(e) => update((p) => setOrDelete(p, "after", e.currentTarget.value))}
            />
            <TextInput
              label="Updated before"
              type="date"
              value={before}
              onChange={(e) => update((p) => setOrDelete(p, "before", e.currentTarget.value))}
            />
            <Switch
              label="Stale only"
              checked={stale}
              onChange={(e) => update((p) => setOrDelete(p, "stale", e.currentTarget.checked ? "1" : ""))}
            />
            <Switch
              label="Include superseded"
              checked={superseded}
              onChange={(e) => update((p) => setOrDelete(p, "superseded", e.currentTarget.checked ? "1" : ""))}
            />
            <Menu>
              <Menu.Target>
                <Button variant="default">Sort: {sortLabel}</Button>
              </Menu.Target>
              <Menu.Dropdown>
                {SORTS.map((s) => (
                  <Menu.Item key={s.value} onClick={() => update((p) => p.set("sort", s.value))}>
                    {s.label}
                  </Menu.Item>
                ))}
              </Menu.Dropdown>
            </Menu>
          </Group>
          {documents.error ? <StatusPage kind="500" /> : null}
          <DocumentTable
            key={filterKey}
            rows={rows}
            authorityRanks={ranks}
            nextCursor={documents.data?.next_cursor ?? null}
            onCursor={(c) => setPaging({ key: filterKey, cursor: c })}
            onSelect={(d) => update((p) => p.set("doc", d.uuid))}
            loading={documents.isLoading}
          />
        </Stack>
        <DocumentPanel doc={chosen} authorityRank={chosen ? ranks[chosen.authority] : undefined} onClose={() => update((p) => p.delete("doc"))} />
      </Grid.Col>
    </Grid>
  );
}
