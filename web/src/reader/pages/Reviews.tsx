import { Anchor, Stack, Title } from "@mantine/core";
import { Notifications } from "@mantine/notifications";
import "@mantine/notifications/styles.css";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { hubApi } from "../../shared/api/client";
import { ApiError, unwrap } from "../../shared/api/errors";
import { queryKeys, staleTime } from "../../shared/api/queries";
import type { components } from "../../shared/api/schema";
import { DataTable, type DataColumn } from "../../shared/components/DataTable";
import { ExtractionBadge } from "../../shared/components/ExtractionBadge";
import StatusPage from "../../shared/components/StatusPage";
import { ConfidentialityBadge } from "../components/ConfidentialityBadge";

type ReviewRow = components["schemas"]["ReviewRow"];

const columns: DataColumn<ReviewRow>[] = [
  {
    id: "title",
    header: "Title",
    cell: (r) => (
      <>
        <Anchor component={Link} to={`/reviews/${r.revision}`}>
          {r.title}
        </Anchor>{" "}
        <ConfidentialityBadge localOnly={r.local_only} />
      </>
    ),
  },
  { id: "group", header: "Group", cell: (r) => r.group },
  { id: "number", header: "Revision", cell: (r) => r.number },
  { id: "submitter", header: "Submitted by", cell: (r) => r.submitter },
  { id: "submitted_at", header: "Submitted", cell: (r) => r.submitted_at },
  { id: "extraction", header: "Extraction", cell: (r) => <ExtractionBadge state={r.extraction} /> },
];

export default function Reviews() {
  const reviews = useQuery({
    queryKey: queryKeys.reviews,
    staleTime: staleTime.list,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/reviews")),
  });
  if (reviews.error instanceof ApiError && reviews.error.status === 403) return <StatusPage kind={403} />;
  if (reviews.error) return <StatusPage kind={500} />;
  return (
    <Stack>
      <Notifications />
      <Title order={1} size="h2">
        Reviews
      </Title>
      <DataTable
        label="Reviews"
        columns={columns}
        data={reviews.data?.items ?? []}
        loading={reviews.isPending}
        emptyTitle="Nothing is waiting for your review."
        getRowId={(r) => r.revision}
      />
    </Stack>
  );
}
