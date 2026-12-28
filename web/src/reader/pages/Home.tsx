import { Anchor, Group, List, Stack, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { hubApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys, staleTime } from "../../shared/api/queries";
import AuthorityBadge from "../../shared/components/AuthorityBadge";
import { useBranding } from "../../shared/theme/BrandingProvider";
import ConfidentialityBadge from "../components/ConfidentialityBadge";
import type { DocumentRow } from "../components/DocumentTable";

function useDocuments(params: Record<string, unknown>) {
  return useQuery({
    queryKey: queryKeys.documents(params),
    staleTime: staleTime.list,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/documents", { params: { query: params as never } })),
  });
}

function DocumentList({ title, rows, date }: { title: string; rows: DocumentRow[]; date: (d: DocumentRow) => string }) {
  return (
    <Stack gap="xs" component="section" aria-label={title}>
      <Title order={2} size="h3">
        {title}
      </Title>
      {rows.length === 0 ? (
        <Text c="dimmed">Nothing here.</Text>
      ) : (
        <List listStyleType="none" spacing="xs">
          {rows.map((d) => (
            <List.Item key={d.uuid}>
              <Group gap="xs">
                <Anchor component={Link} to={`/doc/${d.uuid}`}>
                  {d.title}
                </Anchor>
                <AuthorityBadge name={d.authority} />
                <ConfidentialityBadge localOnly={d.local_only} />
                <Text size="sm" c="dimmed">
                  {date(d)}
                </Text>
              </Group>
            </List.Item>
          ))}
        </List>
      )}
    </Stack>
  );
}

export default function Home() {
  const config = useBranding();
  const me = useQuery({
    queryKey: queryKeys.me,
    staleTime: staleTime.me,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/me")),
  });
  const recent = useDocuments({ sort: "updated_desc", limit: 10 });
  const due = useDocuments({ sort: "review_by_asc", stale: true, limit: 10 });
  const approver = (me.data?.approver_groups.length ?? 0) > 0;
  const reviews = useQuery({
    queryKey: queryKeys.reviews,
    staleTime: staleTime.list,
    enabled: approver,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/reviews")),
  });
  const waiting = reviews.data?.items.length;

  return (
    <Stack gap="lg">
      <Stack gap={4}>
        <Title order={1}>{config.welcome_title || config.name}</Title>
        {config.welcome_text ? <Text>{config.welcome_text}</Text> : null}
      </Stack>
      {approver && waiting !== undefined ? (
        <Anchor component={Link} to="/reviews">
          {waiting} {waiting === 1 ? "review" : "reviews"} waiting
        </Anchor>
      ) : null}
      <DocumentList title="Recently updated" rows={recent.data?.items ?? []} date={(d) => d.updated_at.slice(0, 10)} />
      <DocumentList
        title="Due for review"
        rows={due.data?.items ?? []}
        date={(d) => (d.review_by ? `review by ${d.review_by}` : "")}
      />
    </Stack>
  );
}
