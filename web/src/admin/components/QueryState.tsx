import { Alert, Loader } from "@mantine/core";
import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";

/** Loading and error states of a query; `children` renders the data. */
export function QueryState<T>({ query, children }: { query: UseQueryResult<T>; children: (data: T) => ReactNode }) {
  if (query.isPending) return <Loader aria-label="Loading" size="sm" />;
  if (query.isError) return <Alert color="red" role="alert">{query.error.message}</Alert>;
  return <>{children(query.data)}</>;
}

export default QueryState;
