import { Badge } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { hubApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys, staleTime } from "../../shared/api/queries";

/** True on the local instance; marks and the filter show only there. The server decides access, not this. */
export function useIsLocalZone(): boolean {
  const me = useQuery({
    queryKey: queryKeys.me,
    staleTime: staleTime.me,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/me")),
  });
  return me.data?.zone === "local";
}

export const CONFIDENTIAL_TEXT = "Confidential – local only";

interface Props {
  localOnly: boolean;
}

export function ConfidentialityBadge({ localOnly }: Props) {
  if (!useIsLocalZone()) return null;
  return (
    <Badge color={localOnly ? "grape" : "gray"} variant="light" tt="none">
      {localOnly ? CONFIDENTIAL_TEXT : "Shared"}
    </Badge>
  );
}

export default ConfidentialityBadge;
