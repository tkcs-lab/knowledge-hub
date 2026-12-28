import { Badge, Checkbox, Group, Paper, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { adminApi } from "../../shared/api/client";
import { unwrap } from "../../shared/api/errors";
import { queryKeys } from "../../shared/api/queries";
import OpForm, { type OpField } from "../components/OpForm";
import QueryState from "../components/QueryState";

const FLAGS = ["filterable", "embed", "sensitive", "indexed"] as const;
const show = (v: unknown) => (v === null || v === undefined ? "default" : String(v));

function DeleteDataset({ name, onApplied }: { name: string; onApplied: () => void }) {
  const [withQueries, setWithQueries] = useState(false);
  return (
    <Stack gap="xs">
      <Checkbox label="Also delete saved queries" checked={withQueries} onChange={(e) => setWithQueries(e.currentTarget.checked)} />
      <OpForm
        op="dataset.delete"
        fixed={{ dataset: name, delete_saved_queries: withQueries }}
        alwaysConfirm
        confirmText={`Delete ${name} with its rows, history and mirrored records? This cannot be undone.`}
        submitLabel="Delete dataset"
        onApplied={onApplied}
      />
    </Stack>
  );
}

export default function Datasets() {
  const qc = useQueryClient();
  const datasets = useQuery({ queryKey: queryKeys.admin.datasets, queryFn: async () => unwrap(await adminApi.GET("/api/datasets")) });
  const refresh = () => void qc.invalidateQueries({ queryKey: queryKeys.admin.datasets });
  return (
    <Stack>
      <Title order={1} size="h2">Datasets</Title>
      <QueryState query={datasets}>
        {({ datasets: rows, rules, audience_options: audiences }) => {
          const titleField: OpField = {
            name: "title",
            label: "Title",
            maxLength: rules.title_max,
            errorText: `Enter 1 to ${rules.title_max} characters.`,
          };
          const descriptionField: OpField = {
            name: "description",
            label: "Description",
            required: false,
            maxLength: rules.description_max,
            counter: true,
            errorText: `At most ${rules.description_max} characters.`,
          };
          const audienceHint = "Active groups from kh.yaml. Their members can read the dataset's rows.";
          return (
          <>
            {rows.length === 0 ? <Text>No datasets yet.</Text> : null}
            {rows.map((d) => (
              <Paper key={d.name} withBorder p="md" component="section" aria-label={`Dataset ${d.name}`}>
                <Stack gap="xs">
                  <Title order={2} size="h3">{d.title ?? d.name} <Text span c="dimmed" size="sm">({d.name})</Text></Title>
                  <Text size="sm">
                    Audiences: {d.audiences.join(", ") || "none"} · Rows: {d.rows_estimate ?? "unknown"} · History: {show(d.history)} · Max outdated: {show(d.max_outdated_percent)}%
                  </Text>
                  <Table aria-label={`Columns of ${d.name}`}>
                    <Table.Thead><Table.Tr>{["Column", "Type", "Choices", "Flags"].map((h) => <Table.Th key={h}>{h}</Table.Th>)}</Table.Tr></Table.Thead>
                    <Table.Tbody>
                      {d.columns.map((c) => (
                        <Table.Tr key={c.name}>
                          <Table.Td>{c.name}</Table.Td>
                          <Table.Td>{c.type}</Table.Td>
                          <Table.Td>{c.choices.join(", ")}</Table.Td>
                          <Table.Td><Group gap={4}>{FLAGS.filter((f) => c[f]).map((f) => <Badge key={f} variant="light">{f}</Badge>)}</Group></Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                  <Title order={3} size="h4">Settings</Title>
                  <OpForm
                    op="dataset.set"
                    fixed={{ dataset: d.name }}
                    summary="Leave a field empty to keep it."
                    fields={[
                      { ...titleField, required: false },
                      descriptionField,
                      { name: "title_column", label: "Title column", required: false },
                      { name: "audiences", label: "Audiences", options: audiences, hint: audienceHint, required: false },
                      { name: "max_outdated_percent", label: "Max outdated percent", number: true, required: false },
                    ]}
                    submitLabel="Save settings"
                    onApplied={refresh}
                  />
                  <Group align="flex-start">
                    <OpForm op="dataset.set" fixed={{ dataset: d.name, history: true }} submitLabel="Keep history" onApplied={refresh} />
                    <OpForm op="dataset.set" fixed={{ dataset: d.name, history: false, confirm: true }} confirmText={`Stop keeping history of ${d.name}? The stored history is deleted and cannot be restored.`} submitLabel="Stop history" onApplied={refresh} />
                  </Group>
                  <Title order={3} size="h4">Columns</Title>
                  <OpForm
                    op="dataset.add_column"
                    fixed={{ dataset: d.name }}
                    fields={[
                      {
                        name: "column",
                        label: "New column name",
                        hint: `Lower case letters, digits and underscores; starts with a letter; at most ${rules.column_max} characters.`,
                        pattern: rules.column_pattern,
                        maxLength: rules.column_max,
                        errorText: "Use the characters and length described above.",
                      },
                      { name: "type", label: "Type" },
                      { name: "label", label: "Label", required: false },
                      { name: "choices", label: "Choices (comma separated)", list: true, required: false },
                      { name: "ref", label: "Reference dataset", required: false },
                      { name: "source_name", label: "Source name", required: false },
                    ]}
                    submitLabel="Add column"
                    onApplied={refresh}
                  />
                  <OpForm op="dataset.rename_column" fixed={{ dataset: d.name }} fields={[{ name: "column", label: "Column to rename" }, { name: "new_name", label: "New name" }]} submitLabel="Rename column" onApplied={refresh} />
                  <OpForm op="dataset.set_choices" fixed={{ dataset: d.name }} fields={[{ name: "column", label: "Column" }, { name: "choices", label: "Choices (comma separated)", list: true }]} submitLabel="Set choices" onApplied={refresh} />
                  <OpForm op="dataset.set_flags" fixed={{ dataset: d.name }} summary="Set a flag with its own form below; labels are optional." fields={[{ name: "column", label: "Column" }, { name: "label", label: "Label", required: false }, { name: "source_name", label: "Source name", required: false }]} submitLabel="Set label" onApplied={refresh} />
                  <Group align="flex-start">
                    {FLAGS.flatMap((f) => [true, false].map((on) => (
                      <OpForm key={`${f}${on}`} op="dataset.set_flags" fixed={{ dataset: d.name, [f]: on }} fields={[{ name: "column", label: `Column to ${on ? "mark" : "unmark"} ${f}` }]} submitLabel={`${on ? "Mark" : "Unmark"} ${f}`} onApplied={refresh} />
                    )))}
                  </Group>
                  <OpForm op="dataset.drop_column" fixed={{ dataset: d.name, confirm: true }} confirmText={`Drop this column of ${d.name}? Its values are deleted and cannot be restored.`} fields={[{ name: "column", label: "Column to drop" }]} submitLabel="Drop column" onApplied={refresh} />
                  <Title order={3} size="h4">Delete</Title>
                  <DeleteDataset name={d.name} onApplied={refresh} />
                </Stack>
              </Paper>
            ))}
            <Title order={2} size="h3">Create a dataset</Title>
            <OpForm
              op="dataset.create"
              fields={[
                {
                  name: "dataset",
                  label: "Dataset name",
                  hint: `Lower case letters, digits and single underscores; starts with a letter; no underscore at the end; at most ${rules.name_max} characters. It cannot be changed later.`,
                  pattern: rules.name_pattern,
                  maxLength: rules.name_max,
                  errorText: "Use the characters and length described above.",
                },
                titleField,
                { name: "audiences", label: "Audiences", options: audiences, hint: audienceHint },
                descriptionField,
              ]}
              submitLabel="Create dataset"
              onApplied={refresh}
            />
          </>
          );
        }}
      </QueryState>
    </Stack>
  );
}
