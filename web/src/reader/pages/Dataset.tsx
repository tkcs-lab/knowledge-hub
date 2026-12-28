import { Alert, Anchor, Group, Select, Stack, Text, TextInput, Title } from "@mantine/core";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { hubApi } from "../../shared/api/client";
import { ApiError, unwrap } from "../../shared/api/errors";
import { queryKeys, staleTime } from "../../shared/api/queries";
import { type DataColumn, DataTable, type Sort } from "../../shared/components/DataTable";
import StatusPage from "../../shared/components/StatusPage";
import { ConfidentialityBadge } from "../components/ConfidentialityBadge";

const OPS = [
  { value: "eq", label: "is" },
  { value: "ne", label: "is not" },
  { value: "gt", label: ">" },
  { value: "ge", label: "≥" },
  { value: "lt", label: "<" },
  { value: "le", label: "≤" },
];

/** A dataset's rows: a table with one filter (column, operator, value), server sort and an `as_of` date. */
export default function Dataset() {
  const name = useParams().name ?? "";
  const [search, setSearch] = useSearchParams();
  const asOf = search.get("as_of") ?? "";
  const [sort, setSort] = useState<Sort | null>(null);
  const [column, setColumn] = useState<string | null>(null);
  const [op, setOp] = useState("eq");
  const [value, setValue] = useState("");

  const datasets = useQuery({
    queryKey: queryKeys.datasets,
    staleTime: staleTime.list,
    queryFn: async () => unwrap(await hubApi.GET("/api/v1/datasets")),
  });
  const info = datasets.data?.datasets.find((d) => d.name === name);

  const where = useMemo(() => {
    if (!column || value === "") return "";
    const type = info?.columns.find((c) => c.name === column)?.type;
    const numeric = type === "number" && !Number.isNaN(Number(value));
    return JSON.stringify([{ column, op, value: numeric ? Number(value) : value }]);
  }, [column, op, value, info]);

  const params = {
    limit: 100,
    ...(where ? { where } : {}),
    ...(sort ? { order: [`${sort.desc ? "-" : ""}${sort.id}`] } : {}),
    ...(asOf ? { as_of: asOf } : {}),
  };
  const rows = useQuery({
    queryKey: queryKeys.datasetRows(name, params),
    staleTime: staleTime.list,
    enabled: info !== undefined,
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(await hubApi.GET("/api/v1/datasets/{name}/rows", { params: { path: { name }, query: params as never } })),
  });

  const columns = useMemo<DataColumn<unknown[]>[]>(
    () => (rows.data?.columns ?? []).map((c, i) => ({ id: c, header: c, sortable: true, cell: (r) => String(r[i] ?? "") })),
    [rows.data?.columns],
  );

  if (datasets.data && !info) return <StatusPage kind="404" />;
  const error = datasets.error ?? rows.error;
  if (error instanceof ApiError && error.code === "not_found") return <StatusPage kind="404" />;

  return (
    <Stack>
      <Anchor component={Link} to="/datasets" size="sm">
        Datasets
      </Anchor>
      <Group gap="xs">
        <Title order={1} size="h2">
          {info?.title || name}
        </Title>
        {info ? <ConfidentialityBadge localOnly={info.local_only} /> : null}
      </Group>
      {info?.description ? <Text>{info.description}</Text> : null}
      <Group align="flex-end">
        <Select
          label="Filter column"
          data={(info?.columns ?? []).filter((c) => c.filterable).map((c) => c.name)}
          value={column}
          onChange={setColumn}
          clearable
        />
        <Select label="Operator" data={OPS} value={op} onChange={(v) => setOp(v ?? "eq")} allowDeselect={false} w={110} />
        <TextInput label="Value" value={value} onChange={(e) => setValue(e.currentTarget.value)} />
        <TextInput
          label="As of"
          type="date"
          value={asOf}
          disabled={info?.history === false}
          onChange={(e) =>
            setSearch(
              (prev) => {
                const next = new URLSearchParams(prev);
                if (e.currentTarget.value) next.set("as_of", e.currentTarget.value);
                else next.delete("as_of");
                return next;
              },
              { replace: true },
            )
          }
        />
      </Group>
      {error ? (
        <Alert color="red" role="alert">
          {error.message}
        </Alert>
      ) : null}
      {rows.data?.truncated ? <Text size="sm" c="dimmed">Showing the first 100 rows.</Text> : null}
      <DataTable
        columns={columns}
        data={rows.data?.rows ?? []}
        sort={sort}
        onSort={setSort}
        loading={rows.isLoading}
        emptyTitle="No rows match."
        caption={info?.title || name}
      />
    </Stack>
  );
}
