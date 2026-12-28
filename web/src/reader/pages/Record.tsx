import { Alert, Anchor, Group, Stack, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router";
import { hubApi } from "../../shared/api/client";
import { ApiError, unwrap } from "../../shared/api/errors";
import { queryKeys, staleTime } from "../../shared/api/queries";
import { AuthorityBadge } from "../../shared/components/AuthorityBadge";
import StatusPage from "../../shared/components/StatusPage";
import { isHttpUrl } from "../../shared/security/safeUrl";
import { ConfidentialityBadge } from "../components/ConfidentialityBadge";

/** The read-only view of a record (`rec:`): title, body as text, source (3.7). */
export default function Record() {
  const uuid = useParams().uuid ?? "";
  const record = useQuery({
    queryKey: queryKeys.record(uuid),
    staleTime: staleTime.list,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/records/{id}", { params: { path: { id: uuid } } })),
  });
  if (record.error instanceof ApiError && record.error.code === "not_found") return <StatusPage kind="404" />;
  if (record.error) {
    return (
      <Alert color="red" role="alert">
        {record.error.message}
      </Alert>
    );
  }
  const r = record.data;
  if (!r) return <Text c="dimmed">Loading…</Text>;
  return (
    <Stack>
      <Title order={1} size="h2">
        {r.title}
      </Title>
      <Group gap="xs">
        <AuthorityBadge name={r.authority} />
        <ConfidentialityBadge localOnly={r.local_only} />
        {r.outdated ? <Text size="sm" c="dimmed">Outdated</Text> : null}
        <Text size="sm" c="dimmed">
          {r.labels.join(", ")}
        </Text>
      </Group>
      <Text style={{ whiteSpace: "pre-wrap" }}>{r.body}</Text>
      <Text size="sm" c="dimmed">
        Source:{" "}
        {isHttpUrl(r.source_url) ? (
          <Anchor href={r.source_url} target="_blank" rel="noopener noreferrer">
            {r.source}
          </Anchor>
        ) : (
          r.source
        )}
        {r.source_ref ? ` (${r.source_ref})` : ""}
        {r.occurred_at ? ` · ${r.occurred_at.slice(0, 10)}` : ""}
      </Text>
    </Stack>
  );
}
