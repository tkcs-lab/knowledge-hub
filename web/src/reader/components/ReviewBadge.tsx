import { Badge } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { hubApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys, staleTime } from "../../shared/api/queries";

/** The number of pending reviews; only approvers ask, and nothing shows for zero. */
export function ReviewBadge({ approver }: { approver: boolean }) {
  const reviews = useQuery({
    queryKey: queryKeys.reviews,
    staleTime: staleTime.list,
    enabled: approver,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/reviews")),
  });
  const count = reviews.data?.items.length ?? 0;
  if (!approver || count === 0) return null;
  return (
    <Badge size="sm" circle aria-label={`${count} pending reviews`}>
      {count}
    </Badge>
  );
}

export default ReviewBadge;
