import { useQuery } from "@tanstack/react-query";
import { hubApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";

/** The stored text of a document (`/content`); one cache entry for every tab that shows it. */
export function useDocumentContent(id: string, revision: number | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.documentContent(id, revision),
    enabled,
    queryFn: async () =>
      unwrap(
        await hubApi.GET("/api/v1/documents/{id}/content", {
          params: { path: { id }, query: revision === undefined ? {} : { revision } },
        }),
      ),
  });
}
